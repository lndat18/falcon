"""Integration PostgreSQL cho mail chưa có mã shipment (`unassigned_spec.md` mục 5, 8, 9).

Chỉ chạy khi có `TEST_DATABASE_URL`; mỗi test dùng một schema riêng.
"""

import os
import shutil
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from psycopg import Connection
from psycopg.rows import DictRow

from falcon.backend.ingestion.models import ParsedAttachment, ParsedEmail
from falcon.backend.ingestion.repository import IngestionRepository
from falcon.backend.shipments.repository import ShipmentRepository
from falcon.backend.storage.connection import make_dict_connection
from falcon.backend.storage.migrate import MIGRATIONS_DIR, apply_migrations, pending_migrations

pytestmark = pytest.mark.integration

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
T0 = datetime(2026, 11, 1, 10, 0, tzinfo=UTC)


@pytest.fixture
def conn() -> Iterator[Connection[DictRow]]:
    if not TEST_DATABASE_URL:
        pytest.skip("cần TEST_DATABASE_URL")
    schema = f"t_{uuid.uuid4().hex}"
    admin = make_dict_connection(TEST_DATABASE_URL)
    admin.execute(f"CREATE SCHEMA {schema}")
    connection = make_dict_connection(TEST_DATABASE_URL)
    connection.execute(f"SET search_path TO {schema}")
    try:
        yield connection
    finally:
        connection.close()
        admin.execute(f"DROP SCHEMA {schema} CASCADE")
        admin.close()


@pytest.fixture
def repo(conn: Connection[DictRow]) -> IngestionRepository:
    apply_migrations(conn)
    return IngestionRepository(conn)


@pytest.fixture
def reader(conn: Connection[DictRow], repo: IngestionRepository) -> ShipmentRepository:
    return ShipmentRepository(conn)


def _mail(
    message_id: str,
    subject: str = "no code",
    sent_at: datetime | None = T0,
    in_reply_to: str = "",
    reference_ids: list[str] | None = None,
    **extra: object,
) -> ParsedEmail:
    return ParsedEmail(
        message_id=message_id,
        subject=subject,
        from_addr="a@x.com",
        to_addrs=["b@x.com"],
        cc_addrs=[],
        sent_at=sent_at,
        body_text="body",
        in_reply_to=in_reply_to,
        reference_ids=reference_ids or [],
        attachments=[],
        **extra,
    )


def _ingest(
    repo: IngestionRepository,
    mail: ParsedEmail,
    codes: list[str] | None = None,
    folder: str = "INBOX",
    uid: int | None = None,
) -> None:
    repo.ingest_email(
        mail,
        codes or [],
        folder,
        1,
        uid or abs(hash(mail.message_id + folder)) % 10**6,
        lambda a: None,
    )


def _id(conn: Connection[DictRow], message_id: str) -> int:
    row = conn.execute("SELECT id FROM emails WHERE message_id = %s", (message_id,)).fetchone()
    assert row is not None
    return int(row["id"])


def _count(conn: Connection[DictRow], table: str) -> int:
    row = conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()  # noqa: S608
    assert row is not None
    return int(row["n"])


def _codes_of(conn: Connection[DictRow], message_id: str) -> list[str]:
    return [
        r["code"]
        for r in conn.execute(
            "SELECT s.code FROM shipment_emails se JOIN shipments s ON s.id = se.shipment_id "
            "JOIN emails e ON e.id = se.email_id WHERE e.message_id = %s ORDER BY s.code",
            (message_id,),
        )
    ]


# --- migration 010 (mục 5) ---


def test_migration_010_applies_after_009_with_existing_data(
    conn: Connection[DictRow], tmp_path: Path
) -> None:
    """Mục 5/9: migration 010 trên DB có dữ liệu cũ; state cũ có all_mail=false."""
    old_dir = tmp_path / "old"
    old_dir.mkdir()
    for path in MIGRATIONS_DIR.glob("*.sql"):
        if int(path.name.split("_")[0]) <= 9:
            shutil.copy(path, old_dir / path.name)
    apply_migrations(conn, old_dir)
    conn.execute(
        "INSERT INTO emails (message_id, subject, from_addr, to_addrs, cc_addrs, body_text, "
        "in_reply_to, reference_ids) VALUES "
        "('<old>', 's', 'a@x', '{}', '{}', 'b', '<p>', ARRAY['<root>','<x>']), "
        "('<bare>', 's', 'a@x', '{}', '{}', 'b', '', NULL), "
        "('<irt>', 's', 'a@x', '{}', '{}', 'b', '<p2>', '{}')"
    )
    conn.execute("INSERT INTO sync_state (folder, uidvalidity, last_uid) VALUES ('INBOX', 1, 5)")

    assert pending_migrations(conn) != []
    assert 10 in apply_migrations(conn)
    assert pending_migrations(conn) == []

    state = conn.execute("SELECT all_mail FROM sync_state WHERE folder = 'INBOX'").fetchone()
    assert state is not None and state["all_mail"] is False
    keys = {
        r["message_id"]: r["thread_key"]
        for r in conn.execute("SELECT message_id, thread_key FROM emails")
    }
    assert keys == {"<old>": "<root>", "<bare>": "<bare>", "<irt>": "<p2>"}
    assert _count(conn, "emails") == 3


def test_thread_key_generated_rule(repo: IngestionRepository, conn: Connection[DictRow]) -> None:
    """Mục 5: thread_key = References[1] > In-Reply-To > Message-ID."""
    _ingest(repo, _mail("<r>", reference_ids=["<root>", "<mid>"], in_reply_to="<mid>"))
    _ingest(repo, _mail("<i>", in_reply_to="<parent>"))
    _ingest(repo, _mail("<n>"))

    rows = {
        r["message_id"]: r["thread_key"]
        for r in conn.execute("SELECT message_id, thread_key FROM emails")
    }

    assert rows == {"<r>": "<root>", "<i>": "<parent>", "<n>": "<n>"}


def test_thread_key_index_exists(conn: Connection[DictRow], repo: IngestionRepository) -> None:
    """Mục 5: có index trên emails(thread_key)."""
    rows = conn.execute(
        "SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema() "
        "AND tablename = 'emails'"
    ).fetchall()
    assert any("thread_key" in r["indexdef"] for r in rows)


# --- sync state / known_uids (mục 8) ---


def test_save_sync_state_sets_all_mail_true(repo: IngestionRepository) -> None:
    """Mục 8: `save_sync_state` luôn ghi all_mail=true."""
    assert repo.get_sync_state("INBOX") is None
    repo.save_sync_state("INBOX", 5, 10)
    state = repo.get_sync_state("INBOX")
    assert state is not None
    assert (state.uidvalidity, state.last_uid, state.all_mail) == (5, 10, True)


def test_save_sync_state_resets_legacy_flag(
    repo: IngestionRepository, conn: Connection[DictRow]
) -> None:
    """Mục 8: ghi đè state cũ (all_mail=false) thành true."""
    conn.execute(
        "INSERT INTO sync_state (folder, uidvalidity, last_uid, all_mail) "
        "VALUES ('INBOX', 1, 3, false)"
    )
    state = repo.get_sync_state("INBOX")
    assert state is not None and state.all_mail is False
    repo.save_sync_state("INBOX", 1, 4)
    state = repo.get_sync_state("INBOX")
    assert state is not None and state.all_mail is True


def test_known_uids_scoped_by_folder_and_uidvalidity(repo: IngestionRepository) -> None:
    """Mục 8: `known_uids(folder, uidvalidity)` chỉ trả UID của đúng cặp đó."""
    repo.ingest_email(_mail("<a>"), [], "INBOX", 1, 11, lambda a: None)
    repo.ingest_email(_mail("<b>"), ["AE-1"], "INBOX", 1, 12, lambda a: None)
    repo.ingest_email(_mail("<c>"), [], "INBOX", 2, 13, lambda a: None)
    repo.ingest_email(_mail("<d>"), [], "AE", 1, 14, lambda a: None)

    assert repo.known_uids("INBOX", 1) == {11, 12}
    assert repo.known_uids("INBOX", 2) == {13}
    assert repo.known_uids("Missing", 1) == set()


# --- ingest_email với codes rỗng (mục 9) ---


def test_ingest_without_codes_stores_email_source_attachment(
    repo: IngestionRepository, conn: Connection[DictRow]
) -> None:
    """Mục 9: mail không mã có emails, email_sources, attachments; không shipment_emails."""
    att = ParsedAttachment(
        filename="a.pdf",
        content_type="application/pdf",
        size_bytes=1,
        sha256="c" * 64,
        content=b"x",
    )
    stored: list[str] = []
    mail = _mail("<a>").model_copy(update={"attachments": [att]})

    is_new = repo.ingest_email(mail, [], "INBOX", 1, 1, lambda a: stored.append(a.sha256))
    again = repo.ingest_email(mail, [], "INBOX", 1, 1, lambda a: stored.append(a.sha256))

    assert (is_new, again) == (True, False)
    assert stored == ["c" * 64]
    assert [_count(conn, t) for t in ("emails", "email_sources", "attachments")] == [1, 1, 1]
    assert _count(conn, "shipment_emails") == 0
    assert _count(conn, "shipments") == 0


def test_same_message_in_two_folders_is_one_row_with_both_folders(
    repo: IngestionRepository, conn: Connection[DictRow], reader: ShipmentRepository
) -> None:
    """Mục 9: cùng message_id ở AE và INBOX: một dòng, `folders` có cả hai."""
    _ingest(repo, _mail("<same>"), folder="AE", uid=1)
    _ingest(repo, _mail("<same>"), folder="INBOX", uid=2)

    result = reader.list_unassigned()

    assert _count(conn, "emails") == 1
    assert _count(conn, "email_sources") == 2
    [item] = result.items
    assert sorted(item.folders) == ["AE", "INBOX"]


# --- attach_threads_to_shipments (mục 8, 9) ---


def test_attach_unassigned_first_then_coded(
    repo: IngestionRepository, conn: Connection[DictRow], reader: ShipmentRepository
) -> None:
    """Mục 9: R rời đến trước, M có mã cùng thread đến sau -> R gắn vào AE-1."""
    _ingest(repo, _mail("<root>"))
    _ingest(
        repo,
        _mail("<reply>", "Re: AE-1 x", in_reply_to="<root>", reference_ids=["<root>"]),
        ["AE-1"],
    )
    assert [i.id for i in reader.list_unassigned().items] == [_id(conn, "<root>")]

    assert repo.attach_threads_to_shipments() == 1

    assert _codes_of(conn, "<root>") == ["AE-1"]
    assert reader.list_unassigned().items == []
    assert repo.attach_threads_to_shipments() == 0


def test_attach_coded_first_then_unassigned(
    repo: IngestionRepository, conn: Connection[DictRow], reader: ShipmentRepository
) -> None:
    """Mục 9: thứ tự đến ngược lại cho cùng kết quả."""
    _ingest(repo, _mail("<root>", "AE-1 x"), ["AE-1"])
    _ingest(repo, _mail("<r2>", in_reply_to="<root>", reference_ids=["<root>"]))

    assert repo.attach_threads_to_shipments() == 1

    assert _codes_of(conn, "<r2>") == ["AE-1"]
    assert reader.list_unassigned().total == 0


def test_attach_attaches_all_unassigned_in_thread(
    repo: IngestionRepository, conn: Connection[DictRow]
) -> None:
    """Mục 8: chèn cho mọi mail rời cùng thread_key; trả số dòng mới."""
    _ingest(repo, _mail("<root>", "AE-1 x"), ["AE-1"])
    for name in ("<u1>", "<u2>", "<u3>"):
        _ingest(repo, _mail(name, reference_ids=["<root>"]))
    _ingest(repo, _mail("<other>"))

    assert repo.attach_threads_to_shipments() == 3

    assert _codes_of(conn, "<other>") == []
    assert _count(conn, "shipment_emails") == 4


def test_attach_skips_thread_with_two_shipments(
    repo: IngestionRepository, conn: Connection[DictRow], reader: ShipmentRepository
) -> None:
    """Mục 9: thread có mail ở hai shipment khác nhau -> mail rời giữ nguyên."""
    _ingest(repo, _mail("<a>", "AE-1", reference_ids=["<root>"]), ["AE-1"])
    _ingest(repo, _mail("<b>", "AE-2", reference_ids=["<root>"]), ["AE-2"])
    _ingest(repo, _mail("<u>", reference_ids=["<root>"]))

    assert repo.attach_threads_to_shipments() == 0

    assert _codes_of(conn, "<u>") == []
    assert reader.list_unassigned().total == 1


def test_attach_single_mail_with_two_codes_is_ambiguous(
    repo: IngestionRepository, conn: Connection[DictRow]
) -> None:
    """Mục 8: distinct shipment_id = 1; một mail có hai mã tạo hai shipment -> không gắn."""
    _ingest(repo, _mail("<a>", "AE-1 AE-2", reference_ids=["<root>"]), ["AE-1", "AE-2"])
    _ingest(repo, _mail("<u>", reference_ids=["<root>"]))

    assert repo.attach_threads_to_shipments() == 0
    assert _codes_of(conn, "<u>") == []


def test_attach_does_nothing_without_coded_mail_in_thread(
    repo: IngestionRepository, conn: Connection[DictRow]
) -> None:
    """Mục 8: thread chỉ toàn mail rời thì để nguyên."""
    _ingest(repo, _mail("<a>"))
    _ingest(repo, _mail("<b>", reference_ids=["<a>"]))

    assert repo.attach_threads_to_shipments() == 0
    assert _count(conn, "shipment_emails") == 0


def test_attach_does_not_touch_coded_mail_of_other_shipments(
    repo: IngestionRepository, conn: Connection[DictRow]
) -> None:
    """Mục 8: chỉ chèn cho mail rời, mail đã có mã giữ nguyên liên kết."""
    _ingest(repo, _mail("<a>", "AE-1", reference_ids=["<root>"]), ["AE-1"])
    _ingest(repo, _mail("<b>", "AE-1", reference_ids=["<root>"]), ["AE-1"])

    assert repo.attach_threads_to_shipments() == 0
    assert _count(conn, "shipment_emails") == 2


# --- ShipmentRepository (mục 8, 9) ---


def test_list_unassigned_excludes_coded_mail(
    repo: IngestionRepository, reader: ShipmentRepository, conn: Connection[DictRow]
) -> None:
    """Mục 9: mail có mã không xuất hiện ở Unassigned."""
    _ingest(repo, _mail("<c>", "AE-9 x"), ["AE-9"])
    _ingest(repo, _mail("<u>"))

    result = reader.list_unassigned()

    assert [i.id for i in result.items] == [_id(conn, "<u>")]
    assert result.total == 1


def test_list_unassigned_order_newest_first_nulls_last_then_id_desc(
    repo: IngestionRepository, reader: ShipmentRepository, conn: Connection[DictRow]
) -> None:
    """Mục 7: `sent_at DESC NULLS LAST, id DESC`."""
    _ingest(repo, _mail("<old>", sent_at=T0))
    _ingest(repo, _mail("<new>", sent_at=T0 + timedelta(days=1)))
    _ingest(repo, _mail("<nul1>", sent_at=None))
    _ingest(repo, _mail("<nul2>", sent_at=None))

    ids = [i.id for i in reader.list_unassigned().items]

    assert ids == [_id(conn, m) for m in ("<new>", "<old>", "<nul2>", "<nul1>")]


def test_list_unassigned_summary_fields(
    repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    """Mục 8: các trường của `UnassignedSummary`."""
    mail = _mail("<u>", "Hello", from_name="Ann")
    _ingest(repo, mail, folder="INBOX", uid=1)

    [item] = reader.list_unassigned().items

    assert (item.subject, item.from_addr, item.from_name) == ("Hello", "a@x.com", "Ann")
    assert item.sent_at == T0
    assert item.folders == ["INBOX"]
    assert item.attachment_count == 0
    assert item.is_read is False


def test_attachment_count_excludes_inline_images(
    repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    """Mục 7: số file không tính ảnh nhúng."""
    pdf = ParsedAttachment(
        filename="a.pdf",
        content_type="application/pdf",
        size_bytes=1,
        sha256="a" * 64,
        content=b"x",
    )
    img = ParsedAttachment(
        filename="i.png",
        content_type="image/png",
        size_bytes=1,
        sha256="b" * 64,
        content=b"x",
        content_id="logo",
    )
    mail = _mail("<u>", body_html='<img src="cid:logo">').model_copy(
        update={"attachments": [pdf, img]}
    )
    repo.ingest_email(mail, [], "INBOX", 1, 1, lambda a: None)

    [item] = reader.list_unassigned().items

    assert item.attachment_count == 1


def test_sent_folder_mail_counts_as_read(
    repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    """Mục 8 + quy ước hiện có: mail ở Sent Items luôn đã đọc."""
    _ingest(repo, _mail("<s>"), folder="Sent Items", uid=1)
    [item] = reader.list_unassigned().items
    assert item.is_read is True
    assert reader.count_unassigned_unread() == 0


def test_unread_total_and_count_follow_mark_read(
    repo: IngestionRepository, reader: ShipmentRepository, conn: Connection[DictRow]
) -> None:
    """Mục 8: `unread_total` và `count_unassigned_unread` giảm khi đánh dấu đã đọc."""
    _ingest(repo, _mail("<a>"))
    _ingest(repo, _mail("<b>"))
    _ingest(repo, _mail("<c>", "AE-1"), ["AE-1"])  # có mã: không tính
    assert reader.count_unassigned_unread() == 2
    assert reader.list_unassigned().unread_total == 2

    reader.mark_email_read(_id(conn, "<a>"))

    assert reader.count_unassigned_unread() == 1
    result = reader.list_unassigned()
    assert result.unread_total == 1
    assert {i.is_read for i in result.items} == {True, False}


@pytest.mark.parametrize("field", ["subject", "from_addr", "from_name"])
def test_list_unassigned_query_matches_partial_case_insensitive(
    repo: IngestionRepository,
    reader: ShipmentRepository,
    conn: Connection[DictRow],
    field: str,
) -> None:
    """Mục 7: `q` khớp một phần, không phân biệt hoa/thường trên subject/from_addr/from_name."""
    base = {"subject": "plain", "from_addr": "z@z.com", "from_name": "Zed"}
    _ingest(repo, _mail("<hit>").model_copy(update={**base, field: "Needle Value"}))
    _ingest(repo, _mail("<miss>").model_copy(update=base))

    result = reader.list_unassigned("eEDLE val")

    assert [i.id for i in result.items] == [_id(conn, "<hit>")]
    assert result.total == 1


def test_list_unassigned_limit_and_total(
    repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    """Mục 7/8: cắt `limit` nhưng `total` là tổng thật; trả mới nhất."""
    for n in range(5):
        _ingest(repo, _mail(f"<m{n}>", f"s{n}", sent_at=T0 + timedelta(hours=n)))

    result = reader.list_unassigned(limit=2)

    assert result.total == 5
    assert [i.subject for i in result.items] == ["s4", "s3"]


@pytest.mark.parametrize("limit", [0, -1])
def test_list_unassigned_rejects_bad_limit(reader: ShipmentRepository, limit: int) -> None:
    """Mục 8: `limit` phải >= 1."""
    with pytest.raises(ValueError):  # noqa: PT011
        reader.list_unassigned(limit=limit)


def test_list_unassigned_empty(reader: ShipmentRepository) -> None:
    """Mục 8: DB rỗng trả danh sách rỗng, không lỗi."""
    result = reader.list_unassigned()
    assert (result.items, result.total, result.unread_total) == ([], 0, 0)


def test_get_unassigned_email(
    repo: IngestionRepository, reader: ShipmentRepository, conn: Connection[DictRow]
) -> None:
    """Mục 8/9: trả EmailView cho mail rời; None nếu không có hoặc đã thuộc shipment."""
    _ingest(repo, _mail("<u>", "Hi", from_name="Ann", body_html="<p>x</p>"))
    _ingest(repo, _mail("<c>", "AE-1"), ["AE-1"])

    view = reader.get_unassigned_email(_id(conn, "<u>"))

    assert view is not None
    assert (view.subject, view.from_name, view.body_text, view.body_html) == (
        "Hi",
        "Ann",
        "body",
        "<p>x</p>",
    )
    assert view.message_id == "<u>"
    assert reader.get_unassigned_email(_id(conn, "<c>")) is None
    assert reader.get_unassigned_email(999_999) is None


def test_get_unassigned_email_includes_attachments(
    repo: IngestionRepository, reader: ShipmentRepository, conn: Connection[DictRow]
) -> None:
    """Mục 7/8: EmailView có danh sách file đính kèm."""
    att = ParsedAttachment(
        filename="a.pdf",
        content_type="application/pdf",
        size_bytes=1,
        sha256="a" * 64,
        content=b"x",
    )
    repo.ingest_email(
        _mail("<u>").model_copy(update={"attachments": [att]}), [], "INBOX", 1, 1, lambda a: None
    )

    view = reader.get_unassigned_email(_id(conn, "<u>"))

    assert view is not None
    assert [a.filename for a in view.attachments] == ["a.pdf"]


def test_get_unassigned_email_none_after_attach(
    repo: IngestionRepository, reader: ShipmentRepository, conn: Connection[DictRow]
) -> None:
    """Mục 9: sau khi tự gắn, mail không còn là mail rời."""
    _ingest(repo, _mail("<root>"))
    _ingest(repo, _mail("<m>", "AE-1", reference_ids=["<root>"]), ["AE-1"])
    repo.attach_threads_to_shipments()

    assert reader.get_unassigned_email(_id(conn, "<root>")) is None


def test_get_email_shipment_code(
    repo: IngestionRepository, reader: ShipmentRepository, conn: Connection[DictRow]
) -> None:
    """Mục 8: code đầu tiên theo thứ tự; None nếu rời hoặc không có."""
    _ingest(repo, _mail("<two>", "AE-2 AE-1"), ["AE-2", "AE-1"])
    _ingest(repo, _mail("<u>"))

    assert reader.get_email_shipment_code(_id(conn, "<two>")) == "AE-1"
    assert reader.get_email_shipment_code(_id(conn, "<u>")) is None
    assert reader.get_email_shipment_code(999_999) is None


def test_index_views_ignore_unassigned(
    repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    """Mục 7: danh sách shipment không tính mail rời."""
    _ingest(repo, _mail("<u>"))
    _ingest(repo, _mail("<c>", "AE-1"), ["AE-1"])

    summaries = reader.list_shipments()

    assert [(s.code, s.email_count) for s in summaries] == [("AE-1", 1)]


# --- mark_unassigned_read (bổ sung "Mark all as read") ---


def _read_at(conn: Connection[DictRow], message_id: str) -> datetime | None:
    row = conn.execute("SELECT read_at FROM emails WHERE message_id = %s", (message_id,)).fetchone()
    assert row is not None
    value: datetime | None = row["read_at"]
    return value


def test_mark_unassigned_read_marks_only_unassigned(
    repo: IngestionRepository, reader: ShipmentRepository, conn: Connection[DictRow]
) -> None:
    """Bổ sung Mark all: đánh dấu mọi mail rời, không đụng mail đã thuộc shipment."""
    _ingest(repo, _mail("<a>"))
    _ingest(repo, _mail("<b>"))
    _ingest(repo, _mail("<c>", "AE-1"), ["AE-1"])

    assert reader.mark_unassigned_read() == 2

    assert _read_at(conn, "<a>") is not None
    assert _read_at(conn, "<b>") is not None
    assert _read_at(conn, "<c>") is None
    assert reader.count_unassigned_unread() == 0
    assert reader.mark_unassigned_read() == 0


def test_mark_unassigned_read_keeps_existing_read_at(
    repo: IngestionRepository, reader: ShipmentRepository, conn: Connection[DictRow]
) -> None:
    """Bổ sung Mark all: mail đã đọc giữ nguyên `read_at`, không tính vào số trả về."""
    _ingest(repo, _mail("<old>"))
    _ingest(repo, _mail("<new>"))
    conn.execute("UPDATE emails SET read_at = %s WHERE message_id = '<old>'", (T0,))

    assert reader.mark_unassigned_read() == 1

    assert _read_at(conn, "<old>") == T0
    assert _read_at(conn, "<new>") is not None


@pytest.mark.parametrize("field", ["subject", "from_addr", "from_name"])
def test_mark_unassigned_read_query_matches_like_list(
    repo: IngestionRepository,
    reader: ShipmentRepository,
    conn: Connection[DictRow],
    field: str,
) -> None:
    """Bổ sung Mark all: khớp một phần, không phân biệt hoa/thường như `list_unassigned`."""
    base = {"subject": "plain", "from_addr": "z@z.com", "from_name": "Zed"}
    _ingest(repo, _mail("<hit>").model_copy(update={**base, field: "Needle Value"}))
    _ingest(repo, _mail("<miss>").model_copy(update=base))

    assert reader.mark_unassigned_read("eEDLE val") == 1

    assert _read_at(conn, "<hit>") is not None
    assert _read_at(conn, "<miss>") is None


@pytest.mark.parametrize("query", ["100%", "a_b"])
def test_mark_unassigned_read_query_treats_wildcards_like_list(
    repo: IngestionRepository,
    reader: ShipmentRepository,
    conn: Connection[DictRow],
    query: str,
) -> None:
    """Bổ sung Mark all: ký tự `%`, `_` khớp y như `list_unassigned`."""
    _ingest(repo, _mail("<lit>", f"x {query} y"))
    _ingest(repo, _mail("<other>", "x 1000 aXb y"))
    listed = {i.id for i in reader.list_unassigned(query).items}

    assert reader.mark_unassigned_read(query) == len(listed)

    marked = {r["id"] for r in conn.execute("SELECT id FROM emails WHERE read_at IS NOT NULL")}
    assert marked == listed


def test_mark_unassigned_read_query_skips_assigned_match(
    repo: IngestionRepository, reader: ShipmentRepository, conn: Connection[DictRow]
) -> None:
    """Bổ sung Mark all: mail đã thuộc shipment khớp `q` vẫn không bị đụng."""
    _ingest(repo, _mail("<u>", "needle"))
    _ingest(repo, _mail("<c>", "AE-1 needle"), ["AE-1"])

    assert reader.mark_unassigned_read("needle") == 1

    assert _read_at(conn, "<c>") is None


def test_mark_unassigned_read_ignores_display_limit(
    repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    """Bổ sung Mark all: không bị giới hạn 500 dòng hiển thị."""
    for n in range(501):
        _ingest(repo, _mail(f"<m{n}>"), uid=n + 1)

    assert reader.mark_unassigned_read() == 501
    assert reader.count_unassigned_unread() == 0


def test_mark_unassigned_read_empty(reader: ShipmentRepository) -> None:
    """Bổ sung Mark all: không có mail thì trả 0, không lỗi."""
    assert reader.mark_unassigned_read() == 0
    assert reader.mark_unassigned_read("nothing") == 0

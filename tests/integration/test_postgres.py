"""Integration với PostgreSQL thật; chỉ chạy khi có `TEST_DATABASE_URL`.

Mỗi test dùng một schema riêng (search_path) rồi xóa, nên không đụng dữ liệu thật.
"""

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from psycopg import Connection
from psycopg.rows import DictRow

from falcon.backend.ingestion.models import ParsedAttachment, ParsedEmail
from falcon.backend.ingestion.repository import SYNC_LOCK_KEY, IngestionRepository
from falcon.backend.shipments.repository import ShipmentRepository
from falcon.backend.storage.connection import make_dict_connection
from falcon.backend.storage.migrate import (
    apply_migrations,
    pending_migrations,
)

pytestmark = pytest.mark.integration

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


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


def _email(
    message_id: str = "<a@x>", subject: str = "AE-49270 hi", sent_at: datetime | None = None
) -> ParsedEmail:
    return ParsedEmail(
        message_id=message_id,
        subject=subject,
        from_addr="a@x.com",
        to_addrs=["b@x.com", "c@x.com"],
        cc_addrs=[],
        sent_at=sent_at,
        body_text="body",
        attachments=[],
    )


def _count(conn: Connection[DictRow], table: str) -> int:
    row = conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()  # noqa: S608
    assert row is not None
    return int(row["n"])


def test_migrate_creates_tables_and_is_rerunnable(conn: Connection[DictRow]) -> None:
    versions = list(range(1, 19))
    assert pending_migrations(conn) == versions
    assert apply_migrations(conn) == versions
    assert apply_migrations(conn) == []
    assert pending_migrations(conn) == []
    tables = {
        r["table_name"]
        for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()"
        )
    }
    assert {
        "shipments",
        "emails",
        "email_sources",
        "shipment_emails",
        "attachments",
        "sync_state",
        "sync_status",
        "schema_migrations",
        "email_gold_labels",
        "gold_shipments",
        "email_signatures",
        "pickup_extractions",  # pickup_extraction_spec.md mục 5.1
        "pickup_requests",  # pickup_extraction_spec.md mục 6.1
        "warehouses",  # warehouses_spec.md
        "shipment_quotes",
        "quote_requests",  # quotes_spec.md
    } <= tables


def test_sync_state_roundtrip(repo: IngestionRepository) -> None:
    assert repo.get_sync_state("INBOX") is None
    repo.save_sync_state("INBOX", 5, 10)
    repo.save_sync_state("INBOX", 6, 0)
    state = repo.get_sync_state("INBOX")
    assert state is not None
    assert (state.uidvalidity, state.last_uid) == (6, 0)


def test_sync_status_keeps_last_success_after_error(
    repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    assert reader.get_sync_status() is None
    repo.record_sync_result()
    first = reader.get_sync_status()
    assert first is not None
    assert first.last_success_at is not None
    assert first.last_error == ""

    repo.record_sync_result("TimeoutError")
    failed = reader.get_sync_status()
    assert failed is not None
    assert failed.last_success_at == first.last_success_at
    assert failed.last_error == "TimeoutError"

    repo.record_sync_result()
    recovered = reader.get_sync_status()
    assert recovered is not None
    assert recovered.last_error == ""


def test_ingest_is_idempotent(repo: IngestionRepository, conn: Connection[DictRow]) -> None:
    stored: list[str] = []
    att = ParsedAttachment(
        filename="a.pdf",
        content_type="application/pdf",
        size_bytes=1,
        sha256="b" * 64,
        content=b"x",
    )
    parsed = _email().model_copy(update={"attachments": [att]})

    first = repo.ingest_email(
        parsed, ["AE-49270"], "INBOX", 1, 1, lambda a: stored.append(a.sha256)
    )
    again = repo.ingest_email(
        parsed, ["AE-49270"], "INBOX", 1, 1, lambda a: stored.append(a.sha256)
    )

    assert (first, again) == (True, False)
    assert stored == ["b" * 64]
    for table in ("emails", "email_sources", "shipments", "shipment_emails", "attachments"):
        assert _count(conn, table) == 1


def test_reingest_fills_only_empty_body_html(
    repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    for uid, html in enumerate(["", "<b>mau</b>", "<i>khac</i>"], start=1):
        parsed = _email().model_copy(update={"body_html": html})
        repo.ingest_email(parsed, ["AE-49270"], "INBOX", 1, uid, lambda a: None)

    detail = reader.get_shipment_detail("AE-49270")

    assert detail is not None
    assert [e.body_html for e in detail.emails] == ["<b>mau</b>"]


def test_reingest_backfills_inline_images_once(
    repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    def image(sha: str, content_id: str = "") -> ParsedAttachment:
        return ParsedAttachment(
            filename="i.png",
            content_type="image/png",
            size_bytes=1,
            sha256=sha * 64,
            content=b"x",
            content_id=content_id,
        )

    stored: list[str] = []
    old = _email().model_copy(update={"attachments": [image("a")]})
    new = _email().model_copy(update={"attachments": [image("a", "one"), image("b", "two")]})
    for uid, mail in enumerate([old, new, new], start=1):
        repo.ingest_email(mail, ["AE-49270"], "INBOX", 1, uid, lambda a: stored.append(a.sha256[0]))

    detail = reader.get_shipment_detail("AE-49270")

    assert detail is not None
    assert [a.content_id for a in detail.emails[0].attachments] == ["one", "two"]
    assert stored == ["a", "b"]


def test_reingest_fills_missing_display_names(
    repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    named = _email().model_copy(
        update={"from_name": "Ann", "to_names": ["Bob", ""], "cc_names": []}
    )
    for uid, mail in enumerate([_email(), named, _email()], start=1):
        repo.ingest_email(mail, ["AE-49270"], "INBOX", 1, uid, lambda a: None)

    detail = reader.get_shipment_detail("AE-49270")

    assert detail is not None
    assert (detail.emails[0].from_name, detail.emails[0].to_names) == ("Ann", ["Bob", ""])


def test_same_email_two_folders_and_two_shipments(
    repo: IngestionRepository, conn: Connection[DictRow]
) -> None:
    parsed = _email(subject="AE-11111 AE-22222")
    repo.ingest_email(parsed, ["AE-11111", "AE-22222"], "INBOX", 1, 1, lambda a: None)
    new = repo.ingest_email(parsed, ["AE-11111", "AE-22222"], "Sent Items", 9, 4, lambda a: None)

    assert new is False
    assert _count(conn, "emails") == 1
    assert _count(conn, "email_sources") == 2
    assert _count(conn, "shipment_emails") == 2


def test_ingest_failure_rolls_back_email(
    repo: IngestionRepository, conn: Connection[DictRow]
) -> None:
    att = ParsedAttachment(
        filename="a", content_type="x/y", size_bytes=1, sha256="c" * 64, content=b"x"
    )
    parsed = _email().model_copy(update={"attachments": [att]})

    def boom(_: ParsedAttachment) -> None:
        raise OSError("disk full")

    with pytest.raises(OSError, match="disk full"):
        repo.ingest_email(parsed, ["AE-49270"], "INBOX", 1, 1, boom)

    for table in ("emails", "email_sources", "shipments", "shipment_emails", "attachments"):
        assert _count(conn, table) == 0


def test_list_shipments_order_count_and_filter(
    repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    t1 = datetime(2026, 11, 1, tzinfo=UTC)
    t2 = datetime(2026, 11, 2, tzinfo=UTC)
    t3 = datetime(2026, 11, 3, tzinfo=UTC)
    repo.ingest_email(
        _email("<1>", "AE-11111 old", t1), ["AE-11111"], "INBOX", 1, 1, lambda a: None
    )
    repo.ingest_email(_email("<2>", "AE-22222 a", t2), ["AE-22222"], "INBOX", 1, 2, lambda a: None)
    repo.ingest_email(_email("<3>", "AE-22222 b", t3), ["AE-22222"], "INBOX", 1, 3, lambda a: None)

    rows = reader.list_shipments()

    assert [r.code for r in rows] == ["AE-22222", "AE-11111"]
    assert rows[0].email_count == 2
    assert rows[0].latest_subject == "AE-22222 b"
    assert rows[0].latest_sent_at == t3
    assert rows[0].first_sent_at == t2
    assert rows[0].latest_from == "a@x.com"
    assert rows[0].attachment_count == 0
    assert [r.code for r in reader.list_shipments("111")] == ["AE-11111"]
    assert [r.code for r in reader.list_shipments("ae-2")] == ["AE-22222"]
    assert reader.list_shipments("%") == []  # ký tự đại diện được escape
    assert reader.list_shipments("_") == []


def test_list_shipments_attachment_count_skips_inline_images_shown_in_body(
    repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    def attachment(
        sha: str, content_id: str = "", content_type: str = "image/png"
    ) -> ParsedAttachment:
        return ParsedAttachment(
            filename="f",
            content_type=content_type,
            size_bytes=1,
            sha256=sha * 64,
            content=b"x",
            content_id=content_id,
        )

    html = (
        "<img src=\"cid:shown@1\"> <img src='cid:shown2'> "
        '<div style="background:url(cid:css-img)"></div> <img src="cid:prefix-long">'
    )
    mail = _email().model_copy(
        update={
            "body_html": html,
            "attachments": [
                attachment("a", "shown@1"),  # có trong HTML: không tính
                attachment("b", "shown2"),  # nháy đơn: không tính
                attachment("c", "css-img"),  # trong url(...): không tính
                attachment("d", "prefix"),  # chỉ trùng tiền tố của `prefix-long`: tính
                attachment("e", "unused"),  # có content_id nhưng HTML không dùng: tính
                attachment("f", "shown@1", "application/pdf"),  # không phải ảnh: tính
                attachment("0"),  # file thường: tính
            ],
        }
    )
    repo.ingest_email(mail, ["AE-49270"], "INBOX", 1, 1, lambda a: None)

    (row,) = reader.list_shipments()

    assert row.attachment_count == 4


def test_inline_flag_follows_body_html_added_later(
    repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    image = ParsedAttachment(
        filename="i.png",
        content_type="image/png",
        size_bytes=1,
        sha256="a" * 64,
        content=b"x",
        content_id="logo",
    )
    without_html = _email().model_copy(update={"attachments": [image]})
    with_html = without_html.model_copy(update={"body_html": '<img src="cid:logo">'})

    repo.ingest_email(without_html, ["AE-49270"], "INBOX", 1, 1, lambda a: None)
    assert reader.list_shipments()[0].attachment_count == 1  # HTML chưa có: chưa biết là ảnh nhúng

    repo.ingest_email(with_html, ["AE-49270"], "INBOX", 1, 2, lambda a: None)  # sync --full

    assert reader.list_shipments()[0].attachment_count == 0


def test_detail_order_nulls_last_and_attachments(
    repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    att = ParsedAttachment(
        filename="a.pdf",
        content_type="application/pdf",
        size_bytes=3,
        sha256="d" * 64,
        content=b"x",
    )
    late = _email("<late>", "late", datetime(2026, 11, 5, tzinfo=UTC)).model_copy(
        update={"attachments": [att]}
    )
    early = _email("<early>", "early", datetime(2026, 11, 1, tzinfo=UTC))
    undated = _email("<none>", "undated", None)
    for uid, mail in enumerate([undated, late, early], start=1):
        repo.ingest_email(mail, ["AE-49270"], "INBOX", 1, uid, lambda a: None)

    detail = reader.get_shipment_detail("ae-49270")

    assert detail is not None
    assert [e.subject for e in detail.emails] == ["late", "early", "undated"]
    assert detail.emails[0].attachments[0].filename == "a.pdf"
    assert detail.emails[1].to_addrs == ["b@x.com", "c@x.com"]
    assert reader.get_shipment_detail("AE-00000") is None
    summary = reader.list_shipments()[0]
    assert (summary.email_count, summary.attachment_count) == (3, 1)


def test_unread_per_email_and_sent_mail_ignored(
    repo: IngestionRepository, reader: ShipmentRepository, conn: Connection[DictRow]
) -> None:
    def ingest(message_id: str, folder: str, uid: int) -> None:
        repo.ingest_email(_email(message_id), ["AE-49270"], folder, 1, uid, lambda a: None)

    def unread() -> int:
        return reader.list_shipments()[0].unread_count

    def email_id(message_id: str) -> int:
        row = conn.execute("SELECT id FROM emails WHERE message_id = %s", (message_id,)).fetchone()
        assert row is not None
        return int(row["id"])

    ingest("<1>", "INBOX", 1)
    ingest("<2>", "AE", 1)
    ingest("<sent>", "Sent Items", 1)
    assert unread() == 2

    detail = reader.get_shipment_detail("AE-49270")
    assert detail is not None
    assert sum(not e.is_read for e in detail.emails) == 2

    reader.mark_email_read(email_id("<1>"))
    reader.mark_email_read(email_id("<1>"))  # lặp lại không đổi gì
    assert unread() == 1

    assert reader.mark_shipment_read("ae-49270") is True
    assert unread() == 0
    assert reader.mark_shipment_read("AE-00000") is False


def test_get_attachment(
    repo: IngestionRepository, reader: ShipmentRepository, conn: Connection[DictRow]
) -> None:
    att = ParsedAttachment(
        filename="a.pdf", content_type="x/y", size_bytes=1, sha256="e" * 64, content=b"x"
    )
    repo.ingest_email(
        _email().model_copy(update={"attachments": [att]}),
        ["AE-49270"],
        "INBOX",
        1,
        1,
        lambda a: None,
    )
    row = conn.execute("SELECT id FROM attachments").fetchone()
    assert row is not None
    stored = reader.get_attachment(row["id"])
    assert stored is not None
    assert (stored.filename, stored.sha256) == ("a.pdf", "e" * 64)
    assert reader.get_attachment(row["id"] + 1000) is None


def test_advisory_lock_exclusive_between_sessions(repo: IngestionRepository) -> None:
    assert TEST_DATABASE_URL
    other_conn = make_dict_connection(TEST_DATABASE_URL)
    other = IngestionRepository(other_conn)
    try:
        assert repo.try_sync_lock() is True
        assert other.try_sync_lock() is False
        repo.release_sync_lock()
        assert other.try_sync_lock() is True
        other.release_sync_lock()
    finally:
        other_conn.close()
    assert SYNC_LOCK_KEY


def test_thread_headers_stored_and_not_overwritten(
    conn: Connection[DictRow], repo: IngestionRepository, reader: ShipmentRepository
) -> None:
    parsed = _email("<new@x>").model_copy(
        update={"in_reply_to": "<p@x>", "reference_ids": ["<r@x>", "<p@x>"]}
    )
    repo.ingest_email(parsed, ["AE-49270"], "INBOX", 1, 1, lambda _: None)
    conn.execute(
        "INSERT INTO emails (message_id, subject, from_addr, to_addrs, cc_addrs) "
        "VALUES ('<old@x>', 's', 'a@x.com', '{}', '{}')"
    )
    old = conn.execute("SELECT id FROM emails WHERE message_id = '<old@x>'").fetchone()
    assert old is not None
    assert repo.set_thread_headers(old["id"], "<q@x>", ["<q@x>"]) is True
    assert repo.set_thread_headers(old["id"], "", []) is False
    conn.execute(
        "INSERT INTO shipment_emails (shipment_id, email_id) "
        "SELECT s.id, %s FROM shipments s WHERE s.code = 'AE-49270'",
        (old["id"],),
    )
    detail = reader.get_shipment_detail("AE-49270")
    assert detail is not None
    by_id = {e.message_id: e for e in detail.emails}
    assert by_id["<new@x>"].in_reply_to == "<p@x>"
    assert by_id["<new@x>"].reference_ids == ["<r@x>", "<p@x>"]
    assert by_id["<old@x>"].in_reply_to == "<q@x>"

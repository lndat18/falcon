"""Integration PostgreSQL cho nhãn chuẩn (`classification_eval_spec.md` mục 3, 6, 7).

Chỉ chạy khi có `TEST_DATABASE_URL`; mỗi test dùng một schema riêng.
"""

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from psycopg import Connection
from psycopg.errors import CheckViolation
from psycopg.rows import DictRow

from falcon.backend.ingestion.models import ParsedEmail
from falcon.backend.ingestion.repository import IngestionRepository
from falcon.backend.shipments.gold import GoldRepository, GoldShipment
from falcon.backend.shipments.parties import Channel
from falcon.backend.storage.connection import make_dict_connection
from falcon.backend.storage.migrate import apply_migrations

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
    apply_migrations(connection)
    try:
        yield connection
    finally:
        connection.close()
        admin.execute(f"DROP SCHEMA {schema} CASCADE")
        admin.close()


@pytest.fixture
def gold(conn: Connection[DictRow]) -> GoldRepository:
    return GoldRepository(conn)


def _add(conn: Connection[DictRow], message_id: str, codes: list[str]) -> int:
    IngestionRepository(conn).ingest_email(
        ParsedEmail(
            message_id=message_id,
            subject="s",
            from_addr="a@x.com",
            to_addrs=["b@x.com"],
            cc_addrs=[],
            sent_at=T0,
            body_text="body",
            in_reply_to="",
            reference_ids=[],
            attachments=[],
        ),
        codes,
        "INBOX",
        1,
        abs(hash(message_id)) % 10**6,
        lambda a: None,
    )
    row = conn.execute("SELECT id FROM emails WHERE message_id = %s", (message_id,)).fetchone()
    assert row is not None
    return int(row["id"])


def _label_row(conn: Connection[DictRow], email_id: int) -> DictRow | None:
    return conn.execute(
        "SELECT party, labeled_at FROM email_gold_labels WHERE email_id = %s", (email_id,)
    ).fetchone()


# --- mục 3: schema ---


def test_check_constraint_rejects_unknown_party(conn: Connection[DictRow]) -> None:
    """Mục 3: nhãn chỉ là một trong 6 nhóm; `unknown` không hợp lệ."""
    email_id = _add(conn, "<a>", ["AE-1"])
    with pytest.raises(CheckViolation):
        conn.execute(
            "INSERT INTO email_gold_labels (email_id, party) VALUES (%s, 'unknown')", (email_id,)
        )


def test_label_deleted_with_email(conn: Connection[DictRow]) -> None:
    """Mục 7: xóa email thì nhãn bị xóa theo (ON DELETE CASCADE)."""
    email_id = _add(conn, "<a>", ["AE-1"])
    conn.execute(
        "INSERT INTO email_gold_labels (email_id, party) VALUES (%s, 'agency')", (email_id,)
    )
    conn.execute("DELETE FROM shipment_emails WHERE email_id = %s", (email_id,))
    conn.execute("DELETE FROM email_sources WHERE email_id = %s", (email_id,))
    conn.execute("DELETE FROM emails WHERE id = %s", (email_id,))
    assert _label_row(conn, email_id) is None


# --- set_label / get_labels ---


def test_set_label_and_get_labels(conn: Connection[DictRow], gold: GoldRepository) -> None:
    """Mục 6: `set_label` ghi nhãn, `get_labels` trả nhãn của email trong shipment."""
    e1 = _add(conn, "<a>", ["AE-1"])
    e2 = _add(conn, "<b>", ["AE-1"])
    _add(conn, "<c>", ["AE-1"])
    gold.set_label(e1, Channel.AGENCY)
    gold.set_label(e2, Channel.SHIPPER)
    assert gold.get_labels("AE-1") == {e1: Channel.AGENCY, e2: Channel.SHIPPER}


def test_get_labels_missing_shipment_is_empty(gold: GoldRepository) -> None:
    """Mục 6: shipment không có → `{}`."""
    assert gold.get_labels("AE-404") == {}


def test_set_label_overwrites_and_updates_timestamp(
    conn: Connection[DictRow], gold: GoldRepository
) -> None:
    """Mục 6: ghi đè nhãn và `labeled_at`."""
    e1 = _add(conn, "<a>", ["AE-1"])
    gold.set_label(e1, Channel.AGENCY)
    conn.execute(
        "UPDATE email_gold_labels SET labeled_at = '2020-01-01+00' WHERE email_id = %s", (e1,)
    )
    gold.set_label(e1, Channel.AIRLINE)
    row = _label_row(conn, e1)
    assert row is not None
    assert row["party"] == "airline"
    assert row["labeled_at"] > datetime(2021, 1, 1, tzinfo=UTC)


def test_set_label_none_deletes(conn: Connection[DictRow], gold: GoldRepository) -> None:
    """Mục 6: `None` xóa nhãn; xóa khi chưa có nhãn không lỗi."""
    e1 = _add(conn, "<a>", ["AE-1"])
    gold.set_label(e1, Channel.AGENCY)
    gold.set_label(e1, None)
    assert _label_row(conn, e1) is None
    gold.set_label(e1, None)


def test_set_label_missing_email_raises(gold: GoldRepository) -> None:
    """Mục 6: email không có → `LookupError`."""
    with pytest.raises(LookupError):
        gold.set_label(999_999, Channel.AGENCY)


def test_label_shared_between_shipments(conn: Connection[DictRow], gold: GoldRepository) -> None:
    """Mục 7: email thuộc nhiều shipment dùng chung một nhãn."""
    e1 = _add(conn, "<a>", ["AE-1", "AE-2"])
    gold.set_label(e1, Channel.TRUCKER)
    assert gold.get_labels("AE-1") == {e1: Channel.TRUCKER}
    assert gold.get_labels("AE-2") == {e1: Channel.TRUCKER}


# --- accept_groups ---


def test_accept_groups_writes_only_unlabeled_in_shipment(
    conn: Connection[DictRow], gold: GoldRepository
) -> None:
    """Mục 6: chỉ ghi email chưa có nhãn và thuộc shipment; trả số dòng đã ghi."""
    e1 = _add(conn, "<a>", ["AE-1"])
    e2 = _add(conn, "<b>", ["AE-1"])
    e3 = _add(conn, "<c>", ["AE-1"])
    other = _add(conn, "<d>", ["AE-2"])
    gold.set_label(e2, Channel.SHIPPER)

    written = gold.accept_groups(
        "AE-1",
        {
            e1: Channel.AGENCY,
            e2: Channel.AIRLINE,  # đã có nhãn: giữ nguyên
            other: Channel.AGENCY,  # ngoài shipment: bỏ qua
            e3: Channel.INTERNAL,
        },
    )

    assert written == 2
    assert gold.get_labels("AE-1") == {
        e1: Channel.AGENCY,
        e2: Channel.SHIPPER,
        e3: Channel.INTERNAL,
    }
    assert _label_row(conn, other) is None


def test_accept_groups_nothing_to_write_returns_zero(
    conn: Connection[DictRow], gold: GoldRepository
) -> None:
    """Mục 7: không còn gì để gán thì trả 0, không lỗi."""
    e1 = _add(conn, "<a>", ["AE-1"])
    gold.set_label(e1, Channel.AGENCY)
    assert gold.accept_groups("AE-1", {e1: Channel.AIRLINE}) == 0
    assert gold.accept_groups("AE-1", {}) == 0


def test_accept_groups_missing_shipment_raises(gold: GoldRepository) -> None:
    """Mục 6: shipment không có → `LookupError`."""
    with pytest.raises(LookupError):
        gold.accept_groups("AE-404", {})


# --- hold-out ---


def test_holdout_default_false_and_toggle(conn: Connection[DictRow], gold: GoldRepository) -> None:
    """Mục 6: không có dòng → False; `set_holdout` bật/tắt."""
    _add(conn, "<a>", ["AE-1"])
    assert gold.is_holdout("AE-1") is False
    gold.set_holdout("AE-1", True)
    assert gold.is_holdout("AE-1") is True
    gold.set_holdout("AE-1", False)
    assert gold.is_holdout("AE-1") is False


def test_holdout_missing_shipment_raises(gold: GoldRepository) -> None:
    """Mục 6: shipment không có → `LookupError`; `is_holdout` vẫn False."""
    with pytest.raises(LookupError):
        gold.set_holdout("AE-404", True)
    assert gold.is_holdout("AE-404") is False


# --- list_gold_shipments ---


def test_list_gold_shipments(conn: Connection[DictRow], gold: GoldRepository) -> None:
    """Mục 6: chỉ shipment có >= 1 nhãn, xếp theo code, kèm labeled/total/holdout."""
    a1 = _add(conn, "<a1>", ["AE-2"])
    _add(conn, "<a2>", ["AE-2"])
    b1 = _add(conn, "<b1>", ["AE-1"])
    _add(conn, "<c1>", ["AE-3"])  # không có nhãn: không liệt kê
    gold.set_label(a1, Channel.AGENCY)
    gold.set_label(b1, Channel.AIRLINE)
    gold.set_holdout("AE-2", True)
    gold.set_holdout("AE-3", True)  # có dòng hold-out nhưng không có nhãn

    assert gold.list_gold_shipments() == [
        GoldShipment(code="AE-1", holdout=False, labeled=1, total=1),
        GoldShipment(code="AE-2", holdout=True, labeled=1, total=2),
    ]


def test_list_gold_shipments_empty(gold: GoldRepository) -> None:
    """Mục 6: chưa có nhãn thì danh sách rỗng."""
    assert gold.list_gold_shipments() == []

"""Integration PostgreSQL cho `ShipmentRepository.week_stats` (`weekly_spec.md` mục 3).

Chỉ chạy khi có `TEST_DATABASE_URL`; mỗi test dùng một schema riêng.
"""

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from psycopg import Connection
from psycopg.rows import DictRow

from falcon.backend.ingestion.models import ParsedEmail
from falcon.backend.ingestion.repository import IngestionRepository
from falcon.backend.shipments.models import WeekStats
from falcon.backend.shipments.repository import ShipmentRepository
from falcon.backend.storage.connection import make_dict_connection
from falcon.backend.storage.migrate import apply_migrations

pytestmark = pytest.mark.integration

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
START = datetime(2026, 11, 2, tzinfo=UTC)
END = datetime(2026, 11, 9, tzinfo=UTC)
INSIDE = START + timedelta(days=2)
BEFORE = START - timedelta(days=2)
AFTER = END + timedelta(days=2)
TICK = timedelta(microseconds=1)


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


def _add(
    conn: Connection[DictRow],
    uid: int,
    sent_at: datetime | None,
    codes: list[str],
    folder: str = "INBOX",
    message_id: str | None = None,
) -> None:
    IngestionRepository(conn).ingest_email(
        ParsedEmail(
            message_id=message_id or f"<m{uid}>",
            subject="s",
            from_addr="a@x.com",
            to_addrs=["b@x.com"],
            cc_addrs=[],
            sent_at=sent_at,
            body_text="body",
            in_reply_to="",
            reference_ids=[],
            attachments=[],
        ),
        codes,
        folder,
        1,
        uid,
        lambda a: None,
    )


def _stats(conn: Connection[DictRow]) -> WeekStats:
    return ShipmentRepository(conn).week_stats(START, END)


def _expect(new: int, active: int, emails: int, unassigned: int) -> WeekStats:
    return WeekStats(
        new_shipments=new, active_shipments=active, emails=emails, unassigned=unassigned
    )


def test_empty_database_is_all_zero(conn: Connection[DictRow]) -> None:
    """Mục 3: không có dữ liệu thì mọi số là 0."""
    assert _stats(conn) == _expect(0, 0, 0, 0)


@pytest.mark.parametrize(
    ("sent_at", "counted"),
    [(START - TICK, False), (START, True), (END - TICK, True), (END, False), (None, False)],
)
def test_range_is_start_inclusive_end_exclusive(
    conn: Connection[DictRow], sent_at: datetime | None, counted: bool
) -> None:
    """Mục 3: `start <= sent_at < end`, áp cho cả email thuộc lô và email rời."""
    _add(conn, 1, sent_at, ["AE-1"])
    _add(conn, 2, sent_at, [])

    n = int(counted)
    assert _stats(conn) == _expect(n, n, n, n)


def test_shared_email_counts_once_but_every_shipment(conn: Connection[DictRow]) -> None:
    """Mục 3: email chung nhiều lô tính một lần ở `emails`."""
    _add(conn, 1, INSIDE, ["AE-1", "AE-2"])

    assert _stats(conn) == _expect(2, 2, 1, 0)


def test_new_versus_active_shipments(conn: Connection[DictRow]) -> None:
    """Mục 3: lô mới là lô có email đầu tiên trong khoảng; lô hoạt động có ít nhất một email."""
    _add(conn, 1, BEFORE, ["AE-1"])  # lô cũ, có email trong khoảng
    _add(conn, 2, INSIDE, ["AE-1"])
    _add(conn, 3, INSIDE, ["AE-2"])  # lô mới, hai email trong khoảng và một email sau
    _add(conn, 4, INSIDE + timedelta(hours=1), ["AE-2"])
    _add(conn, 5, AFTER, ["AE-2"])
    _add(conn, 6, BEFORE, ["AE-3"])  # chỉ trước khoảng
    _add(conn, 7, AFTER, ["AE-4"])  # chỉ sau khoảng
    _add(conn, 8, BEFORE, ["AE-5"])  # có trước và sau, không có trong khoảng
    _add(conn, 9, AFTER, ["AE-5"])

    assert _stats(conn) == _expect(1, 2, 3, 0)


def test_unassigned_are_separate_from_emails(conn: Connection[DictRow]) -> None:
    """Mục 3: email rời chỉ vào `unassigned`; một mail ở hai folder tính một lần."""
    _add(conn, 1, INSIDE, ["AE-1"])
    _add(conn, 2, INSIDE, [])
    _add(conn, 3, INSIDE, [], message_id="<same>")
    _add(conn, 4, INSIDE, [], folder="Sent", message_id="<same>")
    _add(conn, 5, BEFORE, [])

    assert _stats(conn) == _expect(1, 1, 1, 2)

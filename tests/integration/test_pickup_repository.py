"""Integration PostgreSQL: `PickupRepository`, migration 014, 015 (spec pickup mục 5.1, 6.1).

Chỉ chạy khi có `TEST_DATABASE_URL`; mỗi test dùng một schema riêng. Dữ liệu bịa hoàn toàn.
"""

import itertools
import os
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from psycopg import Connection, errors
from psycopg.rows import DictRow

from falcon.backend.ingestion.models import ParsedAttachment, ParsedEmail
from falcon.backend.ingestion.repository import IngestionRepository
from falcon.backend.shipments.pickup import (
    DocumentCandidate,
    PackageLine,
    PickupInfo,
    PickupRepository,
    Sourced,
)
from falcon.backend.storage.connection import make_dict_connection
from falcon.backend.storage.migrate import apply_migrations

pytestmark = pytest.mark.integration

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
SENT = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
_UIDS = itertools.count(1)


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
def repo(conn: Connection[DictRow]) -> PickupRepository:
    return PickupRepository(conn)


def _add(
    conn: Connection[DictRow],
    code: str,
    attachments: list[ParsedAttachment] | None = None,
    sent_at: datetime | None = SENT,
) -> int:
    uid = next(_UIDS)
    message_id = f"<p{uid}@x>"
    IngestionRepository(conn).ingest_email(
        ParsedEmail(
            message_id=message_id,
            subject=f"{code} pickup",
            from_addr="pat@acme-widgets.example",
            to_addrs=["ops@baylinkusa.com"],
            cc_addrs=[],
            sent_at=sent_at,
            body_text="hello",
            attachments=attachments or [],
        ),
        [code],
        "INBOX",
        1,
        uid,
        lambda a: None,
    )
    row = conn.execute("SELECT id FROM emails WHERE message_id = %s", (message_id,)).fetchone()
    assert row is not None
    return int(row["id"])


def _file(name: str, sha: str, content_type: str = "application/pdf") -> ParsedAttachment:
    return ParsedAttachment(
        filename=name, content_type=content_type, size_bytes=3, sha256=sha, content=b"abc"
    )


def _info(city: str = "Testville") -> PickupInfo:
    return PickupInfo(
        packages=[
            PackageLine(
                quantity=Sourced(value="2", email_id=1, quote="2 pallets", verified=True),
                length=Sourced(value="48", filename="packing.pdf"),
                dimension_unit="in",
            )
        ],
        total_weight_unit="kg",
        city=Sourced(value=city, email_id=1, quote=city, verified=True),
        conflicts=["city: khác chứng từ"],
        missing=["zip_code"],
        skipped_files=["notes.docx"],
    )


def _save(repo: PickupRepository, code: str, info: PickupInfo, model: str = "opus") -> None:
    repo.save_result(code, info, model=model, prompt_version="p1", guide_version="g1")


def test_migration_014_columns(conn: Connection[DictRow]) -> None:
    """Mục 5.1: bảng `pickup_extractions`."""
    version = conn.execute("SELECT 1 FROM schema_migrations WHERE version = 14").fetchone()
    assert version is not None
    rows = conn.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = 'pickup_extractions'"
    ).fetchall()
    assert {r["column_name"]: r["data_type"] for r in rows} == {
        "shipment_id": "bigint",
        "info": "jsonb",
        "model": "text",
        "prompt_version": "text",
        "guide_version": "text",
        "created_at": "timestamp with time zone",
    }


def test_save_and_get_round_trip(conn: Connection[DictRow], repo: PickupRepository) -> None:
    """Mục 5.1: lưu rồi đọc; mã không phân biệt hoa thường."""
    _add(conn, "AE-10001")
    info = _info()
    _save(repo, "ae-10001", info)
    record = repo.get("ae-10001")
    assert record is not None
    assert record.code == "AE-10001"
    assert record.info == info
    assert (record.model, record.prompt_version, record.guide_version) == ("opus", "p1", "g1")
    assert record.created_at.tzinfo is not None
    assert repo.get("AE-10001") == record


def test_save_overwrites(conn: Connection[DictRow], repo: PickupRepository) -> None:
    """Mục 5.1: ghi đè bản cũ."""
    _add(conn, "AE-10001")
    _save(repo, "AE-10001", _info())
    _save(repo, "AE-10001", _info("Sampletown"), model="opus-x")
    record = repo.get("AE-10001")
    assert record is not None
    assert record.model == "opus-x"
    assert record.info.city is not None
    assert record.info.city.value == "Sampletown"
    count = conn.execute("SELECT count(*) AS n FROM pickup_extractions").fetchone()
    assert count is not None
    assert count["n"] == 1


def test_save_unknown_shipment(repo: PickupRepository) -> None:
    """Mục 5.1: `LookupError` nếu không có shipment."""
    with pytest.raises(LookupError):
        _save(repo, "AE-40404", _info())


def test_get_absent(conn: Connection[DictRow], repo: PickupRepository) -> None:
    """Mục 5.1."""
    _add(conn, "AE-10001")
    assert repo.get("AE-10001") is None
    assert repo.get("AE-40404") is None


def test_row_deleted_with_shipment(conn: Connection[DictRow], repo: PickupRepository) -> None:
    """Mục 5.1: `shipments` ON DELETE CASCADE."""
    conn.execute("INSERT INTO shipments (code) VALUES ('AE-10002')")
    _save(repo, "AE-10002", _info())
    conn.execute("DELETE FROM shipments WHERE code = 'AE-10002'")
    count = conn.execute("SELECT count(*) AS n FROM pickup_extractions").fetchone()
    assert count is not None
    assert count["n"] == 0


def test_attachments_for(conn: Connection[DictRow], repo: PickupRepository) -> None:
    """Mục 5.1: metadata file đính kèm của đúng các email được hỏi."""
    first = _add(
        conn,
        "AE-10001",
        [_file("packing.pdf", "a" * 64), _file("notes.docx", "b" * 64, "application/msword")],
    )
    second = _add(conn, "AE-10001", [_file("invoice.pdf", "c" * 64)], sent_at=None)
    _add(conn, "AE-10001", [_file("other.pdf", "d" * 64)])
    found = sorted(repo.attachments_for([first, second]), key=lambda c: c.filename)

    def expected(email_id: int, name: str, sha: str, kind: str, sent: datetime | None) -> object:
        return DocumentCandidate(
            email_id=email_id,
            filename=name,
            content_type=kind,
            size_bytes=3,
            sha256=sha,
            sent_at=sent,
        )

    assert found == [
        expected(second, "invoice.pdf", "c" * 64, "application/pdf", None),
        expected(first, "notes.docx", "b" * 64, "application/msword", SENT),
        expected(first, "packing.pdf", "a" * 64, "application/pdf", SENT),
    ]


def test_attachments_for_empty(repo: PickupRepository) -> None:
    """Mục 5.1."""
    assert repo.attachments_for([]) == []


# Yêu cầu trích xuất (mục 6.1)


def _shipment(conn: Connection[DictRow], code: str) -> None:
    conn.execute("INSERT INTO shipments (code) VALUES (%s)", (code,))


def _row(conn: Connection[DictRow], code: str) -> DictRow:
    row = conn.execute(
        "SELECT r.* FROM pickup_requests r JOIN shipments s ON s.id = r.shipment_id "
        "WHERE s.code = %s",
        (code,),
    ).fetchone()
    assert row is not None
    return row


def _age(conn: Connection[DictRow], code: str, column: str, minutes: int) -> None:
    conn.execute(
        f"UPDATE pickup_requests SET {column} = now() - make_interval(mins => %s) "  # noqa: S608
        "WHERE shipment_id = (SELECT id FROM shipments WHERE code = %s)",
        (minutes, code),
    )


def test_migration_015_columns_and_defaults(conn: Connection[DictRow]) -> None:
    """Mục 6.1: bảng `pickup_requests`."""
    version = conn.execute("SELECT 1 FROM schema_migrations WHERE version = 15").fetchone()
    assert version is not None
    rows = conn.execute(
        "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = 'pickup_requests'"
    ).fetchall()
    assert {r["column_name"]: r["data_type"] for r in rows} == {
        "shipment_id": "bigint",
        "status": "text",
        "error": "text",
        "requested_at": "timestamp with time zone",
        "started_at": "timestamp with time zone",
    }
    assert {r["column_name"] for r in rows if r["is_nullable"] == "YES"} == {"started_at"}
    _shipment(conn, "AE-10001")
    conn.execute(
        "INSERT INTO pickup_requests (shipment_id, status) SELECT id, 'pending' FROM shipments"
    )
    row = _row(conn, "AE-10001")
    assert row["error"] == ""
    assert row["requested_at"] is not None
    assert row["started_at"] is None


def test_request_status_is_restricted(conn: Connection[DictRow]) -> None:
    """Mục 6.1: `status` thuộc `pending|running|failed`."""
    _shipment(conn, "AE-10001")
    with pytest.raises(errors.CheckViolation):
        conn.execute(
            "INSERT INTO pickup_requests (shipment_id, status) SELECT id, 'done' FROM shipments"
        )


def test_request_creates_pending(conn: Connection[DictRow], repo: PickupRepository) -> None:
    """Mục 6.1: tạo yêu cầu `pending`; mã không phân biệt hoa thường."""
    _shipment(conn, "AE-10001")
    assert repo.get_request("AE-10001") is None
    repo.request("ae-10001")
    found = repo.get_request("ae-10001")
    assert found is not None
    assert (found.code, found.status, found.error) == ("AE-10001", "pending", "")
    assert found.requested_at.tzinfo is not None


def test_request_unknown_shipment(repo: PickupRepository) -> None:
    """Mục 6.1: `LookupError` nếu không có shipment."""
    with pytest.raises(LookupError):
        repo.request("AE-40404")
    assert repo.get_request("AE-40404") is None


@pytest.mark.parametrize("status", ["pending", "running"])
def test_request_keeps_pending_and_running(
    conn: Connection[DictRow], repo: PickupRepository, status: str
) -> None:
    """Mục 6.1: đang `pending` hoặc `running` thì giữ nguyên; mỗi shipment một yêu cầu."""
    _shipment(conn, "AE-10001")
    repo.request("AE-10001")
    if status == "running":
        assert repo.claim_next() == "AE-10001"
    _age(conn, "AE-10001", "requested_at", 3)
    before = _row(conn, "AE-10001")
    repo.request("AE-10001")
    assert _row(conn, "AE-10001") == before
    assert before["status"] == status


def test_fail_then_request_again(conn: Connection[DictRow], repo: PickupRepository) -> None:
    """Mục 6.1: `fail` ghi lỗi; `request` lại thì `pending`, xóa `error`."""
    _shipment(conn, "AE-10001")
    repo.request("AE-10001")
    repo.claim_next()
    repo.fail("ae-10001", "ERROR-MARK")
    failed = repo.get_request("AE-10001")
    assert failed is not None
    assert (failed.status, failed.error) == ("failed", "ERROR-MARK")
    assert repo.claim_next() is None
    repo.request("ae-10001")
    again = repo.get_request("AE-10001")
    assert again is not None
    assert (again.status, again.error) == ("pending", "")
    assert repo.claim_next() == "AE-10001"


def test_finish_removes_request(conn: Connection[DictRow], repo: PickupRepository) -> None:
    """Mục 6.1: `finish` xóa yêu cầu."""
    _shipment(conn, "AE-10001")
    repo.request("AE-10001")
    repo.claim_next()
    repo.finish("ae-10001")
    assert repo.get_request("AE-10001") is None
    assert repo.claim_next() is None


def test_fail_keeps_saved_result(conn: Connection[DictRow], repo: PickupRepository) -> None:
    """Mục 6.2: thất bại thì giữ kết quả cũ đã lưu."""
    _shipment(conn, "AE-10001")
    _save(repo, "AE-10001", _info())
    record = repo.get("AE-10001")
    repo.request("AE-10001")
    repo.claim_next()
    repo.fail("AE-10001", "boom")
    assert repo.get("AE-10001") == record


def test_claim_next_takes_oldest_pending(conn: Connection[DictRow], repo: PickupRepository) -> None:
    """Mục 6.1: `requested_at` cũ nhất trước; đổi thành `running`, ghi `started_at`."""
    assert repo.claim_next() is None
    for code, minutes in (("AE-10001", 1), ("AE-10002", 9), ("AE-10003", 5)):
        _shipment(conn, code)
        repo.request(code)
        _age(conn, code, "requested_at", minutes)
    assert repo.claim_next() == "AE-10002"
    row = _row(conn, "AE-10002")
    assert row["status"] == "running"
    assert row["started_at"] is not None
    assert [repo.claim_next() for _ in range(3)] == ["AE-10003", "AE-10001", None]


def test_claim_next_retakes_stale_running(
    conn: Connection[DictRow], repo: PickupRepository
) -> None:
    """Mục 6.1: `running` có `started_at` cũ hơn `stale_after` (mặc định 10 phút) được lấy lại."""
    _shipment(conn, "AE-10001")
    repo.request("AE-10001")
    assert repo.claim_next() == "AE-10001"
    _age(conn, "AE-10001", "started_at", 9)
    assert repo.claim_next() is None
    _age(conn, "AE-10001", "started_at", 11)
    old = _row(conn, "AE-10001")["started_at"]
    assert repo.claim_next() == "AE-10001"
    row = _row(conn, "AE-10001")
    assert row["status"] == "running"
    assert row["started_at"] > old


def test_claim_next_custom_stale_after(conn: Connection[DictRow], repo: PickupRepository) -> None:
    """Mục 6.1: tham số `stale_after`."""
    _shipment(conn, "AE-10001")
    repo.request("AE-10001")
    repo.claim_next()
    _age(conn, "AE-10001", "started_at", 3)
    assert repo.claim_next(timedelta(minutes=5)) is None
    assert repo.claim_next(timedelta(minutes=2)) == "AE-10001"


def test_claim_next_is_exclusive(conn: Connection[DictRow], repo: PickupRepository) -> None:
    """Mục 6.1: hai tiến trình không lấy trùng một yêu cầu."""
    assert TEST_DATABASE_URL
    _shipment(conn, "AE-10001")
    repo.request("AE-10001")
    schema = conn.execute("SELECT current_schema() AS name").fetchone()
    assert schema is not None
    other = make_dict_connection(TEST_DATABASE_URL)
    other.execute(f"SET search_path TO {schema['name']}")
    second: list[str | None] = []
    thread = threading.Thread(target=lambda: second.append(PickupRepository(other).claim_next()))
    try:
        with conn.transaction():
            first = repo.claim_next()
            thread.start()
            thread.join(timeout=1)  # tiến trình kia chạy khi lượt này chưa commit
        thread.join(timeout=10)
        assert not thread.is_alive()
    finally:
        other.close()
    assert first == "AE-10001"
    assert second == [None]


def test_request_deleted_with_shipment(conn: Connection[DictRow], repo: PickupRepository) -> None:
    """Mục 6.1: `shipments` ON DELETE CASCADE."""
    _shipment(conn, "AE-10001")
    repo.request("AE-10001")
    conn.execute("DELETE FROM shipments WHERE code = 'AE-10001'")
    count = conn.execute("SELECT count(*) AS n FROM pickup_requests").fetchone()
    assert count is not None
    assert count["n"] == 0


def test_clear_removes_requests_of_that_shipment_only(
    conn: Connection[DictRow], repo: PickupRepository
) -> None:
    for code in ("AE-10001", "AE-10002"):
        _add(conn, code)
        repo.request(code)

    repo.clear("AE-10001")

    assert repo.get_request("AE-10001") is None
    assert repo.get_request("AE-10002") is not None

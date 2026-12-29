"""Integration PostgreSQL cho `PickupRepository` và migration 014 (`pickup_extraction_spec.md` 5.1).

Chỉ chạy khi có `TEST_DATABASE_URL`; mỗi test dùng một schema riêng. Dữ liệu bịa hoàn toàn.
"""

import itertools
import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from psycopg import Connection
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

"""Bảng kho: đọc file và `WarehouseRepository` (warehouses_spec.md). Dữ liệu bịa hoàn toàn."""

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from psycopg import Connection
from psycopg.rows import DictRow

from falcon.backend.shipments.warehouses import WarehouseRepository, load_warehouses
from falcon.backend.storage.connection import make_dict_connection
from falcon.backend.storage.migrate import apply_migrations

pytestmark = pytest.mark.integration

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
EXAMPLE = Path(__file__).resolve().parents[2] / "config" / "warehouses.example.toml"
EXAMPLE_TEXT = EXAMPLE.read_text(encoding="utf-8")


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


def test_replace_all_replaces_previous_rows(conn: Connection[DictRow]) -> None:
    repo = WarehouseRepository(conn)
    example = load_warehouses(EXAMPLE)
    other = example[0].model_copy(update={"airport": "JFK", "emails": ["a@example.com"]})

    repo.replace_all([other, *example])
    assert repo.list_all() == [other, *example]

    repo.replace_all([other])
    assert repo.list_all() == [other]


@pytest.mark.parametrize(
    "text",
    [
        EXAMPLE_TEXT + EXAMPLE_TEXT,
        EXAMPLE_TEXT.replace('"ORD"', '"Chicago"'),
        EXAMPLE_TEXT.replace("phone =", "fax ="),
    ],
)
def test_load_rejects_bad_file(tmp_path: Path, text: str) -> None:
    path = tmp_path / "warehouses.toml"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(ValueError):
        load_warehouses(path)

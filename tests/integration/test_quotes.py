"""`QuoteRepository` (quotes_spec.md). Dữ liệu bịa hoàn toàn."""

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from psycopg import Connection
from psycopg.rows import DictRow

from falcon.backend.shipments.quotes import QuoteOption, QuoteRepository, SiteQuotes
from falcon.backend.storage.connection import make_dict_connection
from falcon.backend.storage.migrate import apply_migrations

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
    apply_migrations(connection)
    try:
        yield connection
    finally:
        connection.close()
        admin.execute(f"DROP SCHEMA {schema} CASCADE")


def _quotes(price: str, shipment: str = "AE-1") -> SiteQuotes:
    return SiteQuotes(
        shipment=shipment,
        site="Web A",
        quoted_at=datetime(2026, 1, 2, 3, 4, tzinfo=UTC),
        ship_date=date(2026, 1, 5),
        inputs="1 kiện",
        options=[QuoteOption(carrier="Hãng X", price=Decimal(price), transit_days=2)],
    )


def test_save_replaces_quotes_of_same_site(conn: Connection[DictRow]) -> None:
    conn.execute("INSERT INTO shipments (code) VALUES ('AE-1')")
    repo = QuoteRepository(conn)

    repo.save(_quotes("10.50"))
    repo.save(_quotes("12.25"))

    stored = repo.list_for_shipment("ae-1")
    assert [o.price for q in stored for o in q.options] == [Decimal("12.25")]


def test_save_unknown_shipment_raises(conn: Connection[DictRow]) -> None:
    with pytest.raises(LookupError):
        QuoteRepository(conn).save(_quotes("10", shipment="AE-404"))

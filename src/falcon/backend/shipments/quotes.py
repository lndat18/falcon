"""Giá trucker đã hỏi cho một lô hàng: đọc, ghi (`quotes_spec.md`)."""

from datetime import date
from decimal import Decimal
from pathlib import Path

from psycopg import Connection
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


def quote_shots(data_dir: Path, shipment: str, site: str) -> list[Path]:
    """Ảnh chụp trang kết quả của một web: `quote_shots/<mã>/<web>-<n>.png`, theo thứ tự `n`."""
    slug = "".join(c for c in site.lower() if c.isascii() and c.isalnum())
    folder = data_dir / "quote_shots" / shipment.upper()
    return sorted(folder.glob(f"{slug}-[0-9].png"))


class QuoteOption(BaseModel):
    """Một mức giá web trả về."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    carrier: str = Field(min_length=1)
    price: Decimal = Field(gt=0)
    transit_days: int | None = Field(default=None, ge=0)


class SiteQuotes(BaseModel):
    """Các mức giá của một web cho một lô hàng, hỏi một lần."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    shipment: str = Field(min_length=1)
    site: str = Field(min_length=1)
    quoted_at: AwareDatetime
    ship_date: date
    inputs: str = Field(min_length=1)
    note: str = ""
    options: list[QuoteOption]


class QuoteRepository:
    """Đọc và ghi bảng `shipment_quotes` (SQL thuần)."""

    def __init__(self, conn: Connection[DictRow]) -> None:
        """Khởi tạo với kết nối trả hàng dạng dict."""
        self._conn = conn

    def save(self, quotes: SiteQuotes) -> None:
        """Ghi, thay bản cũ của cùng web.

        Raises:
            LookupError: Không có shipment này.

        """
        row = self._conn.execute(
            "SELECT id FROM shipments WHERE code = %s", (quotes.shipment.upper(),)
        ).fetchone()
        if row is None:
            raise LookupError(f"Không có shipment {quotes.shipment}.")
        self._conn.execute(
            "INSERT INTO shipment_quotes "
            "(shipment_id, site, quoted_at, ship_date, inputs, note, options) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (shipment_id, site) DO UPDATE SET "
            "quoted_at = EXCLUDED.quoted_at, ship_date = EXCLUDED.ship_date, "
            "inputs = EXCLUDED.inputs, note = EXCLUDED.note, options = EXCLUDED.options",
            (
                row["id"],
                quotes.site,
                quotes.quoted_at,
                quotes.ship_date,
                quotes.inputs,
                quotes.note,
                Jsonb([o.model_dump(mode="json") for o in quotes.options]),
            ),
        )

    def list_for_shipment(self, code: str) -> list[SiteQuotes]:
        """Giá của mọi web đã hỏi cho shipment này, xếp theo tên web."""
        rows = self._conn.execute(
            "SELECT s.code AS shipment, q.site, q.quoted_at, q.ship_date, q.inputs, q.note, "
            "q.options FROM shipment_quotes q JOIN shipments s ON s.id = q.shipment_id "
            "WHERE s.code = %s ORDER BY q.site",
            (code.upper(),),
        )
        return [SiteQuotes.model_validate(row) for row in rows]

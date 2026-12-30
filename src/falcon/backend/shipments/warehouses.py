"""Bảng kho gần sân bay đi: đọc file, ghi và truy vấn (`warehouses_spec.md`).

`config/warehouses.toml` (user sửa, ngoài git) là nguồn; bảng `warehouses` là bản nạp từ file đó.
"""

import os
import tomllib
from collections.abc import Sequence
from pathlib import Path

from psycopg import Connection
from psycopg.rows import DictRow
from pydantic import BaseModel, ConfigDict, Field

DEFAULT_WAREHOUSES_PATH = Path(__file__).resolve().parents[4] / "config" / "warehouses.toml"

_COLUMNS = "airport, name, emails, street, city, state, zip_code, phone, onhand_subject"


class Warehouse(BaseModel):
    """Một kho mà trucker giao hàng tới."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    airport: str = Field(pattern=r"^[A-Z]{3}$")
    name: str = Field(min_length=1)
    emails: list[str] = []
    street: str = Field(min_length=1)
    city: str = Field(min_length=1)
    state: str = Field(pattern=r"^[A-Z]{2}$")
    zip_code: str = Field(pattern=r"^\d{5}(-\d{4})?$")
    phone: str = ""
    onhand_subject: str = ""


def load_warehouses(path: Path | None = None) -> list[Warehouse]:
    """Đọc `warehouses.toml`.

    Args:
        path: Đường dẫn file; mặc định lấy biến `WAREHOUSES_FILE` hoặc `config/warehouses.toml`.

    Raises:
        FileNotFoundError: Không có file.
        ValueError: File sai cú pháp, sai trường, hoặc trùng (sân bay, tên kho).

    """
    file = path or Path(os.environ.get("WAREHOUSES_FILE") or DEFAULT_WAREHOUSES_PATH)
    data = tomllib.loads(file.read_text(encoding="utf-8"))
    warehouses = [Warehouse.model_validate(item) for item in data.get("warehouse", [])]
    keys = [(w.airport, w.name) for w in warehouses]
    if len(keys) != len(set(keys)):
        raise ValueError("Trùng (sân bay, tên kho) trong file kho.")
    return warehouses


class WarehouseRepository:
    """Đọc và ghi bảng `warehouses` (SQL thuần)."""

    def __init__(self, conn: Connection[DictRow]) -> None:
        """Khởi tạo với kết nối trả hàng dạng dict."""
        self._conn = conn

    def replace_all(self, warehouses: Sequence[Warehouse]) -> None:
        """Thay toàn bộ bảng bằng danh sách này, trong một giao dịch."""
        with self._conn.transaction():
            self._conn.execute("DELETE FROM warehouses")
            for w in warehouses:
                self._conn.execute(
                    f"INSERT INTO warehouses ({_COLUMNS}) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        w.airport,
                        w.name,
                        w.emails,
                        w.street,
                        w.city,
                        w.state,
                        w.zip_code,
                        w.phone,
                        w.onhand_subject,
                    ),
                )

    def list_all(self) -> list[Warehouse]:
        """Mọi kho, xếp theo mã sân bay rồi tên."""
        rows = self._conn.execute(f"SELECT {_COLUMNS} FROM warehouses ORDER BY airport, name")
        return [Warehouse.model_validate(row) for row in rows]

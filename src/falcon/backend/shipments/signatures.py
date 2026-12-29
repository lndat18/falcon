"""Đọc/ghi trường chữ ký đã rút (bảng `email_signatures`)."""

from collections.abc import Collection

from psycopg import Connection
from psycopg.rows import DictRow

from falcon.backend.shipments.models import SignatureFields


class SignatureRepository:
    """Kho kết quả rút chữ ký, khóa theo `block_key`."""

    def __init__(self, conn: Connection[DictRow]) -> None:
        """Dùng kết nối đã mở."""
        self._conn = conn

    def get(self, keys: Collection[str]) -> dict[str, SignatureFields]:
        """Kết quả của các khóa đã có."""
        rows = self._conn.execute(
            "SELECT key, name, company, address, phone FROM email_signatures "
            "WHERE key = ANY(%s::text[])",
            (list(keys),),
        ).fetchall()
        return {row["key"]: SignatureFields.model_validate(row) for row in rows}

    def all_keys(self) -> set[str]:
        """Mọi khóa đã lưu, kể cả kết quả rỗng."""
        rows = self._conn.execute("SELECT key FROM email_signatures").fetchall()
        return {row["key"] for row in rows}

    def save(self, key: str, fields: SignatureFields, model: str) -> None:
        """Ghi đè kết quả của một khóa."""
        self._conn.execute(
            "INSERT INTO email_signatures (key, name, company, address, phone, model) "
            "VALUES (%(key)s, %(name)s, %(company)s, %(address)s, %(phone)s, %(model)s) "
            "ON CONFLICT (key) DO UPDATE SET name = EXCLUDED.name, company = EXCLUDED.company, "
            "address = EXCLUDED.address, phone = EXCLUDED.phone, model = EXCLUDED.model, "
            "created_at = now()",
            {"key": key, "model": model, **fields.model_dump()},
        )

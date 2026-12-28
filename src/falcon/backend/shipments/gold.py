"""Nhãn chuẩn do người duyệt: nhóm đúng của từng email và shipment giữ riêng (hold-out).

Nhãn thuộc email, không thuộc shipment, vì nhóm của một email không đổi theo shipment chứa nó.
Dùng để đo phân nhóm bằng code hôm nay và LLM sau này (classification_eval_spec.md).
"""

from psycopg import Connection
from psycopg.rows import DictRow
from pydantic import BaseModel

from falcon.backend.shipments.parties import Channel


class GoldShipment(BaseModel):
    """Một shipment trong bộ nhãn."""

    code: str
    holdout: bool
    labeled: int
    total: int


class GoldRepository:
    """Đọc và ghi nhãn chuẩn (SQL thuần)."""

    def __init__(self, conn: Connection[DictRow]) -> None:
        """Khởi tạo với kết nối trả hàng dạng dict."""
        self._conn = conn

    def get_labels(self, code: str) -> dict[int, Channel]:
        """Nhãn của các email trong shipment; `{}` nếu shipment không có hoặc chưa có nhãn."""
        rows = self._conn.execute(
            "SELECT g.email_id, g.party FROM email_gold_labels g "
            "JOIN shipment_emails se ON se.email_id = g.email_id "
            "JOIN shipments s ON s.id = se.shipment_id WHERE s.code = %s",
            (code.upper(),),
        ).fetchall()
        return {int(row["email_id"]): Channel(row["party"]) for row in rows}

    def set_label(self, email_id: int, party: Channel | None) -> None:
        """Ghi đè nhãn của một email; `None` xóa nhãn.

        Raises:
            LookupError: Không có email này.

        """
        if self._conn.execute("SELECT 1 FROM emails WHERE id = %s", (email_id,)).fetchone() is None:
            raise LookupError(f"Không có email {email_id}")
        if party is None:
            self._conn.execute("DELETE FROM email_gold_labels WHERE email_id = %s", (email_id,))
            return
        self._conn.execute(
            "INSERT INTO email_gold_labels (email_id, party) VALUES (%s, %s) "
            "ON CONFLICT (email_id) DO UPDATE SET party = EXCLUDED.party, labeled_at = now()",
            (email_id, party.value),
        )

    def accept_groups(self, code: str, groups: dict[int, Channel]) -> int:
        """Ghi nhãn cho các email của shipment chưa có nhãn; email đã có nhãn giữ nguyên.

        Args:
            code: Mã shipment.
            groups: `email_id` → nhóm cần ghi; email ngoài shipment bị bỏ qua.

        Returns:
            Số nhãn đã ghi.

        Raises:
            LookupError: Không có shipment này.

        """
        shipment_id = self._shipment_id(code)
        if not groups:
            return 0
        ids = list(groups)
        parties = [groups[email_id].value for email_id in ids]
        cursor = self._conn.execute(
            "INSERT INTO email_gold_labels (email_id, party) "
            "SELECT v.email_id, v.party "
            "FROM unnest(%s::bigint[], %s::text[]) AS v(email_id, party) "
            "JOIN shipment_emails se ON se.email_id = v.email_id AND se.shipment_id = %s "
            "ON CONFLICT (email_id) DO NOTHING",
            (ids, parties, shipment_id),
        )
        return cursor.rowcount

    def set_holdout(self, code: str, holdout: bool) -> None:
        """Bật/tắt giữ riêng cho shipment.

        Raises:
            LookupError: Không có shipment này.

        """
        self._conn.execute(
            "INSERT INTO gold_shipments (shipment_id, holdout) VALUES (%s, %s) "
            "ON CONFLICT (shipment_id) "
            "DO UPDATE SET holdout = EXCLUDED.holdout, updated_at = now()",
            (self._shipment_id(code), holdout),
        )

    def is_holdout(self, code: str) -> bool:
        """Shipment có đang giữ riêng không; `False` khi chưa đặt hoặc không có shipment."""
        row = self._conn.execute(
            "SELECT g.holdout FROM gold_shipments g JOIN shipments s ON s.id = g.shipment_id "
            "WHERE s.code = %s",
            (code.upper(),),
        ).fetchone()
        return bool(row["holdout"]) if row else False

    def holdout_email_ids(self) -> set[int]:
        """Id mọi email nằm trong ít nhất một shipment giữ riêng."""
        rows = self._conn.execute(
            "SELECT DISTINCT se.email_id FROM shipment_emails se "
            "JOIN gold_shipments g ON g.shipment_id = se.shipment_id WHERE g.holdout"
        ).fetchall()
        return {int(row["email_id"]) for row in rows}

    def list_gold_shipments(self) -> list[GoldShipment]:
        """Các shipment có ít nhất một email có nhãn, xếp theo mã."""
        rows = self._conn.execute(
            "SELECT s.code, coalesce(g.holdout, false) AS holdout, "
            "count(l.email_id) AS labeled, count(se.email_id) AS total "
            "FROM shipments s JOIN shipment_emails se ON se.shipment_id = s.id "
            "LEFT JOIN email_gold_labels l ON l.email_id = se.email_id "
            "LEFT JOIN gold_shipments g ON g.shipment_id = s.id "
            "GROUP BY s.code, g.holdout HAVING count(l.email_id) > 0 ORDER BY s.code"
        ).fetchall()
        return [
            GoldShipment(
                code=row["code"],
                holdout=row["holdout"],
                labeled=row["labeled"],
                total=row["total"],
            )
            for row in rows
        ]

    def _shipment_id(self, code: str) -> int:
        row = self._conn.execute(
            "SELECT id FROM shipments WHERE code = %s", (code.upper(),)
        ).fetchone()
        if row is None:
            raise LookupError(f"Không có shipment {code.upper()}")
        return int(row["id"])

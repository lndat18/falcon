"""SQL chỉ đọc: danh sách shipment, email của một shipment, file đính kèm."""

from psycopg import Connection
from psycopg.rows import DictRow

from falcon.backend.shipments.models import (
    AttachmentInfo,
    EmailView,
    ShipmentDetail,
    ShipmentSummary,
    StoredAttachment,
)


class ShipmentRepository:
    """Truy vấn shipment (SQL thuần)."""

    def __init__(self, conn: Connection[DictRow]) -> None:
        """Khởi tạo với kết nối trả hàng dạng dict."""
        self._conn = conn

    def list_shipments(self, query: str | None = None) -> list[ShipmentSummary]:
        """Liệt kê shipment, mail mới nhất lên đầu.

        Args:
            query: Chuỗi con (không phân biệt hoa/thường) cần khớp trong `code`.

        Returns:
            Danh sách tóm tắt shipment.

        """
        pattern = "%"
        if query:
            escaped = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
        rows = self._conn.execute(
            "SELECT s.code, t.email_count, t.attachment_count, t.first_sent_at, "
            "l.sent_at AS latest_sent_at, l.subject AS latest_subject, "
            "l.from_addr AS latest_from "
            "FROM shipments s CROSS JOIN LATERAL ("
            "  SELECT e.subject, e.sent_at, e.from_addr "
            "  FROM shipment_emails se JOIN emails e ON e.id = se.email_id "
            "  WHERE se.shipment_id = s.id "
            "  ORDER BY e.sent_at DESC NULLS LAST, e.id DESC LIMIT 1"
            ") l CROSS JOIN LATERAL ("
            "  SELECT count(*) AS email_count, min(e.sent_at) AS first_sent_at, "
            "  coalesce(sum((SELECT count(*) FROM attachments a WHERE a.email_id = e.id)), 0)"
            "  ::bigint AS attachment_count "
            "  FROM shipment_emails se JOIN emails e ON e.id = se.email_id "
            "  WHERE se.shipment_id = s.id"
            ") t "
            "WHERE s.code ILIKE %s ESCAPE '\\' "
            "ORDER BY l.sent_at DESC NULLS LAST, s.id DESC",
            (pattern,),
        ).fetchall()
        return [ShipmentSummary(**row) for row in rows]

    def get_shipment_detail(self, code: str) -> ShipmentDetail | None:
        """Lấy shipment và các email của nó theo `sent_at` tăng dần.

        Args:
            code: Mã shipment (chuẩn hóa in hoa tại đây).

        Returns:
            `ShipmentDetail`, hoặc `None` nếu không có shipment.

        """
        shipment = self._conn.execute(
            "SELECT id, code FROM shipments WHERE code = %s", (code.upper(),)
        ).fetchone()
        if shipment is None:
            return None
        rows = self._conn.execute(
            "SELECT e.id, e.subject, e.from_addr, e.to_addrs, e.cc_addrs, e.sent_at, "
            "e.body_text "
            "FROM shipment_emails se JOIN emails e ON e.id = se.email_id "
            "WHERE se.shipment_id = %s ORDER BY e.sent_at ASC NULLS LAST, e.id",
            (shipment["id"],),
        ).fetchall()
        attachments = self._attachments_by_email([row["id"] for row in rows])
        emails = [EmailView(**row, attachments=attachments.get(row["id"], [])) for row in rows]
        return ShipmentDetail(code=shipment["code"], emails=emails)

    def get_attachment(self, attachment_id: int) -> StoredAttachment | None:
        """Lấy filename và sha256 của attachment, `None` nếu không có."""
        row = self._conn.execute(
            "SELECT filename, sha256 FROM attachments WHERE id = %s", (attachment_id,)
        ).fetchone()
        return StoredAttachment(**row) if row else None

    def _attachments_by_email(self, email_ids: list[int]) -> dict[int, list[AttachmentInfo]]:
        if not email_ids:
            return {}
        rows = self._conn.execute(
            "SELECT id, email_id, filename, content_type, size_bytes FROM attachments "
            "WHERE email_id = ANY(%s) ORDER BY id",
            (email_ids,),
        ).fetchall()
        grouped: dict[int, list[AttachmentInfo]] = {}
        for row in rows:
            grouped.setdefault(row["email_id"], []).append(
                AttachmentInfo(
                    id=row["id"],
                    filename=row["filename"],
                    content_type=row["content_type"],
                    size_bytes=row["size_bytes"],
                )
            )
        return grouped

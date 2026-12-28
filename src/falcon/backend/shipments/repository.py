"""SQL chỉ đọc: danh sách shipment, email của một shipment, file đính kèm."""

from datetime import datetime

from psycopg import Connection
from psycopg.rows import DictRow

from falcon.backend.shipments.models import (
    SENT_FOLDERS,
    AttachmentInfo,
    EmailView,
    ShipmentDetail,
    ShipmentSummary,
    StoredAttachment,
    SyncStatus,
    UnassignedList,
    UnassignedSummary,
    WeekStats,
)

# Cột dựng `EmailView`; tham số `%s` đầu tiên là danh sách folder "đã gửi".
_EMAIL_VIEW_COLUMNS = (
    "e.id, e.subject, e.from_addr, e.to_addrs, e.cc_addrs, e.sent_at, "
    "e.body_text, e.body_html, e.from_name, e.to_names, e.cc_names, "
    "e.message_id, e.in_reply_to, e.reference_ids, "
    "(e.read_at IS NOT NULL OR EXISTS ("
    "  SELECT 1 FROM email_sources es "
    "  WHERE es.email_id = e.id AND es.folder = ANY(%s))) AS is_read"
)
_UNASSIGNED = "NOT EXISTS (SELECT 1 FROM shipment_emails se WHERE se.email_id = e.id)"
_UNASSIGNED_MATCH = (
    f"{_UNASSIGNED} AND (e.subject ILIKE %(p)s ESCAPE '\\' "
    "OR e.from_addr ILIKE %(p)s ESCAPE '\\' OR e.from_name ILIKE %(p)s ESCAPE '\\')"
)
_UNREAD = (
    "e.read_at IS NULL AND NOT EXISTS ("
    "SELECT 1 FROM email_sources es WHERE es.email_id = e.id AND es.folder = ANY(%s))"
)


def _like_pattern(query: str | None) -> str:
    """Mẫu `ILIKE` khớp một phần chuỗi `query` (rỗng thì khớp tất cả), đã thoát ký tự đặc biệt."""
    if not query or not query.strip():
        return "%"
    escaped = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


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
        pattern = _like_pattern(query)
        rows = self._conn.execute(
            "SELECT s.code, t.email_count, t.attachment_count, t.first_sent_at, "
            "l.sent_at AS latest_sent_at, l.subject AS latest_subject, "
            "l.from_addr AS latest_from, t.unread_count "
            "FROM shipments s CROSS JOIN LATERAL ("
            "  SELECT e.subject, e.sent_at, e.from_addr "
            "  FROM shipment_emails se JOIN emails e ON e.id = se.email_id "
            "  WHERE se.shipment_id = s.id "
            "  ORDER BY e.sent_at DESC NULLS LAST, e.id DESC LIMIT 1"
            ") l CROSS JOIN LATERAL ("
            "  SELECT count(*) AS email_count, min(e.sent_at) AS first_sent_at, "
            "  count(*) FILTER (WHERE e.read_at IS NULL AND NOT EXISTS ("
            "    SELECT 1 FROM email_sources es "
            "    WHERE es.email_id = e.id AND es.folder = ANY(%s)))::bigint AS unread_count, "
            # Không đếm ảnh nhúng đã hiện trong thân mail (`is_inline`, tính sẵn lúc ghi).
            "  (SELECT count(*) FROM attachments a "
            "   JOIN shipment_emails sa ON sa.email_id = a.email_id "
            "   WHERE sa.shipment_id = s.id AND NOT a.is_inline)::bigint AS attachment_count "
            "  FROM shipment_emails se JOIN emails e ON e.id = se.email_id "
            "  WHERE se.shipment_id = s.id"
            ") t "
            "WHERE s.code ILIKE %s ESCAPE '\\' "
            "ORDER BY l.sent_at DESC NULLS LAST, s.id DESC",
            (sorted(SENT_FOLDERS), pattern),
        ).fetchall()
        return [ShipmentSummary(**row) for row in rows]

    def week_stats(self, start: datetime, end: datetime) -> WeekStats:
        """Đếm lô và email có `start <= sent_at < end` trên toàn hộp thư.

        Args:
            start: Đầu khoảng (có múi giờ).
            end: Cuối khoảng, không gồm.

        Returns:
            Lô mới (email đầu tiên nằm trong khoảng), lô hoạt động, email thuộc lô (email chung
            nhiều lô tính một lần) và email chưa có mã.

        """
        row = self._conn.execute(
            "WITH w AS (SELECT e.id, se.shipment_id FROM emails e "
            "  LEFT JOIN shipment_emails se ON se.email_id = e.id "
            "  WHERE e.sent_at >= %(start)s AND e.sent_at < %(end)s) "
            "SELECT count(DISTINCT w.shipment_id) AS active_shipments, "
            "count(DISTINCT w.id) FILTER (WHERE w.shipment_id IS NOT NULL) AS emails, "
            "count(DISTINCT w.id) FILTER (WHERE w.shipment_id IS NULL) AS unassigned, "
            "count(DISTINCT w.shipment_id) FILTER (WHERE NOT EXISTS ("
            "  SELECT 1 FROM shipment_emails o JOIN emails oe ON oe.id = o.email_id "
            "  WHERE o.shipment_id = w.shipment_id AND oe.sent_at < %(start)s)) AS new_shipments "
            "FROM w",
            {"start": start, "end": end},
        ).fetchone()
        return WeekStats.model_validate(row)

    def get_shipment_detail(self, code: str) -> ShipmentDetail | None:
        """Lấy shipment và các email của nó theo `sent_at` giảm dần (mới nhất trước).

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
            f"SELECT {_EMAIL_VIEW_COLUMNS} "
            "FROM shipment_emails se JOIN emails e ON e.id = se.email_id "
            "WHERE se.shipment_id = %s ORDER BY e.sent_at DESC NULLS LAST, e.id DESC",
            (sorted(SENT_FOLDERS), shipment["id"]),
        ).fetchall()
        emails = self._email_views(rows)
        return ShipmentDetail(code=shipment["code"], emails=emails)

    def list_unassigned(self, query: str | None = None, limit: int = 500) -> UnassignedList:
        """Liệt kê mail chưa thuộc shipment nào, mới nhất trước.

        Args:
            query: Chuỗi con (không phân biệt hoa/thường) cần khớp trong subject, địa chỉ
                hoặc tên người gửi.
            limit: Số mail tối đa trả về (>= 1).

        Returns:
            Danh sách đã cắt kèm tổng số khớp bộ lọc và tổng số chưa đọc.

        Raises:
            ValueError: `limit` nhỏ hơn 1.

        """
        if limit < 1:
            raise ValueError("limit phải >= 1")
        pattern = _like_pattern(query)
        where = _UNASSIGNED_MATCH
        rows = self._conn.execute(
            "SELECT e.id, e.subject, e.from_addr, e.from_name, e.sent_at, "
            "ARRAY(SELECT DISTINCT es.folder FROM email_sources es "
            "      WHERE es.email_id = e.id ORDER BY es.folder) AS folders, "
            "(SELECT count(*) FROM attachments a "
            " WHERE a.email_id = e.id AND NOT a.is_inline)::bigint AS attachment_count, "
            "(e.read_at IS NOT NULL OR EXISTS ("
            "  SELECT 1 FROM email_sources es "
            "  WHERE es.email_id = e.id AND es.folder = ANY(%(sent)s))) AS is_read "
            f"FROM emails e WHERE {where} "
            "ORDER BY e.sent_at DESC NULLS LAST, e.id DESC LIMIT %(limit)s",
            {"p": pattern, "sent": sorted(SENT_FOLDERS), "limit": limit},
        ).fetchall()
        total = self._conn.execute(
            f"SELECT count(*) AS n FROM emails e WHERE {where}", {"p": pattern}
        ).fetchone()
        return UnassignedList(
            items=[UnassignedSummary(**row) for row in rows],
            total=int(total["n"]) if total else 0,
            unread_total=self.count_unassigned_unread(),
        )

    def mark_unassigned_read(self, query: str | None = None) -> int:
        """Đánh dấu đã đọc mọi mail chưa thuộc shipment nào và khớp bộ lọc.

        Args:
            query: Cùng cách khớp với `list_unassigned`; rỗng thì đánh dấu tất cả.

        Returns:
            Số mail vừa được đánh dấu.

        """
        cursor = self._conn.execute(
            f"UPDATE emails e SET read_at = now() WHERE e.read_at IS NULL AND {_UNASSIGNED_MATCH}",
            {"p": _like_pattern(query)},
        )
        return cursor.rowcount

    def count_unassigned_unread(self) -> int:
        """Số mail chưa thuộc shipment nào và chưa đọc (mail ở folder đã gửi không tính)."""
        row = self._conn.execute(
            f"SELECT count(*) AS n FROM emails e WHERE {_UNASSIGNED} AND {_UNREAD}",
            (sorted(SENT_FOLDERS),),
        ).fetchone()
        return int(row["n"]) if row else 0

    def get_unassigned_email(self, email_id: int) -> EmailView | None:
        """Lấy một mail rời; `None` nếu không tồn tại hoặc đã thuộc shipment."""
        rows = self._conn.execute(
            f"SELECT {_EMAIL_VIEW_COLUMNS} FROM emails e WHERE e.id = %s AND {_UNASSIGNED}",
            (sorted(SENT_FOLDERS), email_id),
        ).fetchall()
        views = self._email_views(rows)
        return views[0] if views else None

    def get_email_shipment_code(self, email_id: int) -> str | None:
        """Mã shipment đầu tiên (theo thứ tự chữ) của email; `None` nếu mail rời hoặc không có."""
        row = self._conn.execute(
            "SELECT s.code FROM shipment_emails se JOIN shipments s ON s.id = se.shipment_id "
            "WHERE se.email_id = %s ORDER BY s.code LIMIT 1",
            (email_id,),
        ).fetchone()
        return str(row["code"]) if row else None

    def mark_email_read(self, email_id: int) -> None:
        """Đánh dấu một email đã đọc (giữ nguyên thời điểm đọc đầu tiên)."""
        self._conn.execute(
            "UPDATE emails SET read_at = now() WHERE id = %s AND read_at IS NULL", (email_id,)
        )

    def mark_shipment_read(self, code: str) -> bool:
        """Đánh dấu mọi email của shipment đã đọc; `False` nếu không có shipment."""
        shipment = self._conn.execute(
            "SELECT id FROM shipments WHERE code = %s", (code.upper(),)
        ).fetchone()
        if shipment is None:
            return False
        self._conn.execute(
            "UPDATE emails SET read_at = now() WHERE read_at IS NULL AND id IN "
            "(SELECT email_id FROM shipment_emails WHERE shipment_id = %s)",
            (shipment["id"],),
        )
        return True

    def get_attachment(self, attachment_id: int) -> StoredAttachment | None:
        """Lấy filename, sha256, content_type của attachment, `None` nếu không có."""
        row = self._conn.execute(
            "SELECT filename, sha256, content_type FROM attachments WHERE id = %s", (attachment_id,)
        ).fetchone()
        return StoredAttachment(**row) if row else None

    def get_sync_status(self) -> SyncStatus | None:
        """Kết quả lượt sync gần nhất, `None` nếu worker chưa chạy lần nào."""
        row = self._conn.execute(
            "SELECT last_attempt_at, last_success_at, last_error FROM sync_status"
        ).fetchone()
        return SyncStatus(**row) if row else None

    def _email_views(self, rows: list[DictRow]) -> list[EmailView]:
        attachments = self._attachments_by_email([row["id"] for row in rows])
        return [EmailView(**row, attachments=attachments.get(row["id"], [])) for row in rows]

    def _attachments_by_email(self, email_ids: list[int]) -> dict[int, list[AttachmentInfo]]:
        if not email_ids:
            return {}
        rows = self._conn.execute(
            "SELECT id, email_id, filename, content_type, size_bytes, content_id "
            "FROM attachments WHERE email_id = ANY(%s) ORDER BY id",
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
                    content_id=row["content_id"],
                )
            )
        return grouped

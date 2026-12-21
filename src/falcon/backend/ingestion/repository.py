"""SQL ghi của ingestion: khóa worker, con trỏ đồng bộ và ghi email."""

from collections.abc import Callable

from psycopg import Connection
from psycopg.rows import DictRow

from falcon.backend.ingestion.models import FolderSyncState, ParsedAttachment, ParsedEmail

SYNC_LOCK_KEY = 0x66616C63  # "falc": khóa advisory của sync worker


class IngestionRepository:
    """Ghi dữ liệu email vào PostgreSQL (SQL thuần)."""

    def __init__(self, conn: Connection[DictRow]) -> None:
        """Khởi tạo với kết nối autocommit trả hàng dạng dict."""
        self._conn = conn

    def try_sync_lock(self) -> bool:
        """Thử lấy advisory lock của sync worker (theo phiên).

        Returns:
            True nếu lấy được; False nếu worker khác đang giữ.

        """
        row = self._conn.execute(
            "SELECT pg_try_advisory_lock(%s) AS ok", (SYNC_LOCK_KEY,)
        ).fetchone()
        return bool(row and row["ok"])

    def release_sync_lock(self) -> None:
        """Nhả advisory lock của sync worker."""
        self._conn.execute("SELECT pg_advisory_unlock(%s)", (SYNC_LOCK_KEY,))

    def get_sync_state(self, folder: str) -> FolderSyncState | None:
        """Đọc con trỏ đồng bộ của folder, `None` nếu chưa có."""
        row = self._conn.execute(
            "SELECT uidvalidity, last_uid, all_mail FROM sync_state WHERE folder = %s", (folder,)
        ).fetchone()
        return FolderSyncState(**row) if row else None

    def save_sync_state(self, folder: str, uidvalidity: int, last_uid: int) -> None:
        """Ghi (upsert) con trỏ đồng bộ của folder, đánh dấu đã quét mọi mail (`all_mail`)."""
        self._conn.execute(
            "INSERT INTO sync_state (folder, uidvalidity, last_uid, all_mail) "
            "VALUES (%s, %s, %s, true) "
            "ON CONFLICT (folder) DO UPDATE SET uidvalidity = EXCLUDED.uidvalidity, "
            "last_uid = EXCLUDED.last_uid, all_mail = true",
            (folder, uidvalidity, last_uid),
        )

    def known_uids(self, folder: str, uidvalidity: int) -> set[int]:
        """UID của folder (đúng `uidvalidity`) đã có trong `email_sources`."""
        rows = self._conn.execute(
            "SELECT uid FROM email_sources WHERE folder = %s AND uidvalidity = %s",
            (folder, uidvalidity),
        ).fetchall()
        return {int(row["uid"]) for row in rows}

    def attach_threads_to_shipments(self) -> int:
        """Gắn mail rời vào shipment khi cùng chuỗi reply với mail đã có mã.

        Chỉ gắn khi các mail đã có mã trong chuỗi (`thread_key`) thuộc đúng một shipment;
        chuỗi dính hai shipment trở lên thì giữ nguyên, không đoán. Idempotent.

        Returns:
            Số dòng `shipment_emails` mới.

        """
        result = self._conn.execute(
            "WITH threads AS ("
            "  SELECT e.thread_key, min(se.shipment_id) AS shipment_id "
            "  FROM emails e JOIN shipment_emails se ON se.email_id = e.id "
            "  GROUP BY e.thread_key HAVING count(DISTINCT se.shipment_id) = 1"
            ") INSERT INTO shipment_emails (shipment_id, email_id) "
            "SELECT t.shipment_id, e.id FROM threads t "
            "JOIN emails e ON e.thread_key = t.thread_key "
            "WHERE NOT EXISTS (SELECT 1 FROM shipment_emails x WHERE x.email_id = e.id) "
            "ON CONFLICT DO NOTHING"
        )
        return result.rowcount

    def record_sync_result(self, error: str = "") -> None:
        """Ghi kết quả một lượt sync để web hiển thị.

        Args:
            error: Mô tả ngắn lỗi (không chứa nội dung mail hay mật khẩu); rỗng là thành công.

        """
        self._conn.execute(
            "INSERT INTO sync_status (id, last_attempt_at, last_success_at, last_error) "
            "VALUES (1, now(), CASE WHEN %(error)s = '' THEN now() END, %(error)s) "
            "ON CONFLICT (id) DO UPDATE SET last_attempt_at = EXCLUDED.last_attempt_at, "
            "last_success_at = coalesce(EXCLUDED.last_success_at, sync_status.last_success_at), "
            "last_error = EXCLUDED.last_error",
            {"error": error},
        )

    def ingest_email(
        self,
        parsed: ParsedEmail,
        shipment_codes: list[str],
        folder: str,
        uidvalidity: int,
        uid: int,
        store_attachment: Callable[[ParsedAttachment], None],
    ) -> bool:
        """Ghi một email trong một transaction (idempotent).

        Args:
            parsed: Email đã parse.
            shipment_codes: Mã shipment tìm thấy trong subject; rỗng thì mail được lưu nhưng
                chưa thuộc shipment nào.
            folder: Folder nguồn.
            uidvalidity: UIDVALIDITY của folder lúc fetch.
            uid: UID trong folder.
            store_attachment: Ghi nội dung file ra đĩa; gọi khi email mới hoặc khi
                bổ sung ảnh nhúng còn thiếu của email đã có.

        Returns:
            True nếu email mới được tạo; False nếu đã có (chỉ bổ sung nguồn/liên kết).

        """
        with self._conn.transaction():
            email_id, is_new = self._upsert_email(parsed)
            self._conn.execute(
                "INSERT INTO email_sources (email_id, folder, uidvalidity, uid) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (folder, uidvalidity, uid) DO NOTHING",
                (email_id, folder, uidvalidity, uid),
            )
            for code in shipment_codes:
                self._link_shipment(email_id, code)
            for attachment in parsed.attachments:
                if is_new:
                    store_attachment(attachment)
                    self._insert_attachment(email_id, attachment)
                elif attachment.content_id:
                    self._backfill_inline(email_id, attachment, store_attachment)
        return is_new

    def _upsert_email(self, parsed: ParsedEmail) -> tuple[int, bool]:
        row = self._conn.execute(
            "INSERT INTO emails (message_id, subject, from_addr, to_addrs, cc_addrs, sent_at, "
            "body_text, body_html, from_name, to_names, cc_names, in_reply_to, reference_ids) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (message_id) DO NOTHING RETURNING id",
            (
                parsed.message_id,
                parsed.subject,
                parsed.from_addr,
                parsed.to_addrs,
                parsed.cc_addrs,
                parsed.sent_at,
                parsed.body_text,
                parsed.body_html,
                parsed.from_name,
                parsed.to_names,
                parsed.cc_names,
                parsed.in_reply_to,
                parsed.reference_ids,
            ),
        ).fetchone()
        if row:
            return row["id"], True
        existing = self._conn.execute(
            "SELECT id FROM emails WHERE message_id = %s", (parsed.message_id,)
        ).fetchone()
        if existing is None:
            raise RuntimeError("Email biến mất giữa INSERT và SELECT")
        self._backfill_email(existing["id"], parsed)
        return existing["id"], False

    def _backfill_email(self, email_id: int, parsed: ParsedEmail) -> None:
        """Bổ sung cột mới cho mail lưu trước migration (chạy khi `sync --full`)."""
        self._conn.execute(
            "UPDATE emails SET from_name = %s, to_names = %s, cc_names = %s "
            "WHERE id = %s AND from_name = '' "
            "AND cardinality(to_names) = 0 AND cardinality(cc_names) = 0",
            (parsed.from_name, parsed.to_names, parsed.cc_names, email_id),
        )
        self.set_thread_headers(email_id, parsed.in_reply_to, parsed.reference_ids)
        if parsed.body_html:
            self._conn.execute(
                "UPDATE emails SET body_html = %s WHERE id = %s AND body_html = ''",
                (parsed.body_html, email_id),
            )

    def set_thread_headers(self, email_id: int, in_reply_to: str, reference_ids: list[str]) -> bool:
        """Điền header thread cho email chưa có (không ghi đè giá trị đã điền).

        Args:
            email_id: Id email.
            in_reply_to: Message-id trong `In-Reply-To`, rỗng nếu không có.
            reference_ids: Các message-id trong `References`.

        Returns:
            True nếu dòng được cập nhật.

        """
        result = self._conn.execute(
            "UPDATE emails SET in_reply_to = %s, reference_ids = %s "
            "WHERE id = %s AND reference_ids IS NULL",
            (in_reply_to, reference_ids, email_id),
        )
        return result.rowcount > 0

    def emails_missing_thread_headers(self) -> list[tuple[int, str, int, int]]:
        """Email chưa có header thread, kèm mọi nguồn IMAP của chúng.

        Returns:
            Danh sách `(email_id, folder, uidvalidity, uid)`.

        """
        rows = self._conn.execute(
            "SELECT e.id, es.folder, es.uidvalidity, es.uid "
            "FROM emails e JOIN email_sources es ON es.email_id = e.id "
            "WHERE e.reference_ids IS NULL ORDER BY es.folder, es.uid, e.id"
        ).fetchall()
        return [(r["id"], r["folder"], r["uidvalidity"], r["uid"]) for r in rows]

    def count_missing_thread_headers(self) -> int:
        """Số email còn `reference_ids IS NULL` (kể cả email không còn nguồn nào)."""
        row = self._conn.execute(
            "SELECT count(*) AS n FROM emails WHERE reference_ids IS NULL"
        ).fetchone()
        return int(row["n"]) if row else 0

    def _link_shipment(self, email_id: int, code: str) -> None:
        row = self._conn.execute(
            "INSERT INTO shipments (code) VALUES (%s) "
            "ON CONFLICT (code) DO UPDATE SET code = EXCLUDED.code RETURNING id",
            (code,),
        ).fetchone()
        if row is None:
            raise RuntimeError("Upsert shipment không trả id")
        self._conn.execute(
            "INSERT INTO shipment_emails (shipment_id, email_id) VALUES (%s, %s) "
            "ON CONFLICT DO NOTHING",
            (row["id"], email_id),
        )

    def _backfill_inline(
        self,
        email_id: int,
        attachment: ParsedAttachment,
        store_attachment: Callable[[ParsedAttachment], None],
    ) -> None:
        """Gắn Content-ID cho ảnh nhúng của email lưu trước migration 003."""
        known = self._conn.execute(
            "SELECT 1 FROM attachments WHERE email_id = %s AND content_id = %s",
            (email_id, attachment.content_id),
        ).fetchone()
        if known:
            return
        updated = self._conn.execute(
            "UPDATE attachments SET content_id = %s WHERE id = ("
            "SELECT id FROM attachments WHERE email_id = %s AND sha256 = %s "
            "AND content_id = '' ORDER BY id LIMIT 1)",
            (attachment.content_id, email_id, attachment.sha256),
        )
        if updated.rowcount == 0:
            store_attachment(attachment)
            self._insert_attachment(email_id, attachment)

    def _insert_attachment(self, email_id: int, attachment: ParsedAttachment) -> None:
        self._conn.execute(
            "INSERT INTO attachments "
            "(email_id, filename, content_type, size_bytes, sha256, content_id) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (
                email_id,
                attachment.filename,
                attachment.content_type,
                attachment.size_bytes,
                attachment.sha256,
                attachment.content_id,
            ),
        )

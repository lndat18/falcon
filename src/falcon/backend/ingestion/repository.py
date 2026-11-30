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
            "SELECT uidvalidity, last_uid FROM sync_state WHERE folder = %s", (folder,)
        ).fetchone()
        return FolderSyncState(**row) if row else None

    def save_sync_state(self, folder: str, uidvalidity: int, last_uid: int) -> None:
        """Ghi (upsert) con trỏ đồng bộ của folder."""
        self._conn.execute(
            "INSERT INTO sync_state (folder, uidvalidity, last_uid) VALUES (%s, %s, %s) "
            "ON CONFLICT (folder) DO UPDATE SET "
            "uidvalidity = EXCLUDED.uidvalidity, last_uid = EXCLUDED.last_uid",
            (folder, uidvalidity, last_uid),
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
            shipment_codes: Mã shipment tìm thấy trong subject (không rỗng).
            folder: Folder nguồn.
            uidvalidity: UIDVALIDITY của folder lúc fetch.
            uid: UID trong folder.
            store_attachment: Ghi nội dung file ra đĩa; chỉ gọi khi email mới.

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
            if is_new:
                for attachment in parsed.attachments:
                    store_attachment(attachment)
                    self._insert_attachment(email_id, attachment)
        return is_new

    def _upsert_email(self, parsed: ParsedEmail) -> tuple[int, bool]:
        row = self._conn.execute(
            "INSERT INTO emails (message_id, subject, from_addr, to_addrs, cc_addrs, sent_at, "
            "body_text) VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (message_id) DO NOTHING RETURNING id",
            (
                parsed.message_id,
                parsed.subject,
                parsed.from_addr,
                parsed.to_addrs,
                parsed.cc_addrs,
                parsed.sent_at,
                parsed.body_text,
            ),
        ).fetchone()
        if row:
            return row["id"], True
        existing = self._conn.execute(
            "SELECT id FROM emails WHERE message_id = %s", (parsed.message_id,)
        ).fetchone()
        if existing is None:
            raise RuntimeError("Email biến mất giữa INSERT và SELECT")
        return existing["id"], False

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

    def _insert_attachment(self, email_id: int, attachment: ParsedAttachment) -> None:
        self._conn.execute(
            "INSERT INTO attachments (email_id, filename, content_type, size_bytes, sha256) "
            "VALUES (%s, %s, %s, %s, %s)",
            (
                email_id,
                attachment.filename,
                attachment.content_type,
                attachment.size_bytes,
                attachment.sha256,
            ),
        )

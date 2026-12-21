"""Điền `In-Reply-To` / `References` cho email đã sync trước migration 009.

Chỉ tải vài trăm byte header mỗi thư (qua `HeaderSource`), không đổi trạng thái đã đọc,
idempotent: chỉ chạm email còn `reference_ids IS NULL`.
"""

import logging
from collections import defaultdict
from typing import Protocol

from pydantic import BaseModel

from falcon.backend.ingestion.imap_client import FolderUnavailableError
from falcon.backend.ingestion.models import FolderStatus
from falcon.backend.ingestion.repository import IngestionRepository

logger = logging.getLogger("falcon")


class HeaderSource(Protocol):
    """Nguồn header thread (thật là `ImapClient`, test dùng bản giả)."""

    def open_folder(self, folder: str) -> FolderStatus:
        """Mở folder readonly; ném `FolderUnavailableError` nếu không mở được."""
        ...

    def fetch_thread_headers(self, uids: list[int]) -> dict[int, tuple[str, list[str]]]:
        """`{uid: (in_reply_to, reference_ids)}`; UID không còn trên server thì vắng mặt."""
        ...


class BackfillResult(BaseModel):
    """Kết quả một lượt backfill."""

    updated: int = 0  # email đã điền
    missing_on_server: int = 0  # email không còn UID nào trên server
    stale_uidvalidity: int = 0  # nguồn có uidvalidity khác server hiện tại
    failed_folders: list[str] = []


def backfill_thread_headers(
    repo: IngestionRepository, source: HeaderSource, batch_size: int = 200
) -> BackfillResult:
    """Điền header thread cho mọi email còn thiếu.

    Args:
        repo: Repository (kết nối autocommit nên mỗi email được ghi ngay, lô nào xong là giữ).
        source: Nguồn header (IMAP).
        batch_size: Số UID mỗi lần fetch.

    Returns:
        Số liệu của lượt chạy. Không mở IMAP khi không còn email thiếu.

    """
    rows = repo.emails_missing_thread_headers()
    result = BackfillResult()
    if not rows:
        return result
    by_folder: dict[str, list[tuple[int, int, int]]] = defaultdict(list)
    for email_id, folder, uidvalidity, uid in rows:
        by_folder[folder].append((email_id, uidvalidity, uid))

    filled: set[int] = set()
    unreachable: set[int] = set()  # email có nguồn bị bỏ qua, không tính là "mất trên server"
    for folder, sources in by_folder.items():
        try:
            status = source.open_folder(folder)
        except FolderUnavailableError:
            logger.warning("Backfill: không mở được folder %s", folder)
            result.failed_folders.append(folder)
            unreachable.update(email_id for email_id, _, _ in sources)
            continue
        valid: list[tuple[int, int]] = []
        for email_id, uidvalidity, uid in sources:
            if uidvalidity != status.uidvalidity:
                result.stale_uidvalidity += 1
                unreachable.add(email_id)
            elif email_id not in filled:
                valid.append((email_id, uid))
        result.updated += _fill_folder(repo, source, folder, valid, batch_size, filled)

    all_ids = {email_id for email_id, _, _, _ in rows}
    result.missing_on_server = len(all_ids - filled - unreachable)
    return result


def _fill_folder(
    repo: IngestionRepository,
    source: HeaderSource,
    folder: str,
    sources: list[tuple[int, int]],
    batch_size: int,
    filled: set[int],
) -> int:
    updated = 0
    for start in range(0, len(sources), batch_size):
        batch = sources[start : start + batch_size]
        headers = source.fetch_thread_headers([uid for _, uid in batch])
        for email_id, uid in batch:
            if uid not in headers:
                logger.info("Backfill: folder %s UID %d không còn trên server", folder, uid)
                continue
            in_reply_to, reference_ids = headers[uid]
            filled.add(email_id)
            if repo.set_thread_headers(email_id, in_reply_to, reference_ids):
                updated += 1
    return updated

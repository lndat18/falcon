"""Test sync mail không mã shipment với MailSource/repository giả.

Nguồn: `unassigned_spec.md` mục 6 (luồng sync), 8 (Interface), 9 (biên).
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from email.message import EmailMessage
from pathlib import Path
from typing import cast

from conftest import MessageFactory

from falcon.backend.ingestion.imap_client import FolderUnavailableError
from falcon.backend.ingestion.models import (
    FolderStatus,
    FolderSyncState,
    ParsedAttachment,
    ParsedEmail,
)
from falcon.backend.ingestion.repository import IngestionRepository
from falcon.backend.ingestion.sync import FolderSyncResult, run_sync, sync_all

NO_CODE = "no shipment code here"


class FakeRepository:
    """Repository giả có `known_uids`, `all_mail` và `attach_threads_to_shipments`."""

    def __init__(self) -> None:
        self.emails: dict[str, ParsedEmail] = {}
        self.sources: set[tuple[str, int, int]] = set()
        self.links: set[tuple[str, str]] = set()
        self.state: dict[str, FolderSyncState] = {}
        self.ingest_codes: list[list[str]] = []
        self.fail_on_message_id: str | None = None
        self.attach_calls = 0
        self.events: list[str] = []

    def try_sync_lock(self) -> bool:
        return True

    def release_sync_lock(self) -> None:
        self.events.append("release")

    def get_sync_state(self, folder: str) -> FolderSyncState | None:
        return self.state.get(folder)

    def save_sync_state(self, folder: str, uidvalidity: int, last_uid: int) -> None:
        self.state[folder] = FolderSyncState(
            uidvalidity=uidvalidity, last_uid=last_uid, all_mail=True
        )

    def known_uids(self, folder: str, uidvalidity: int) -> set[int]:
        return {u for f, v, u in self.sources if f == folder and v == uidvalidity}

    def attach_threads_to_shipments(self) -> int:
        self.attach_calls += 1
        self.events.append("attach")
        return 0

    def ingest_email(
        self,
        parsed: ParsedEmail,
        shipment_codes: list[str],
        folder: str,
        uidvalidity: int,
        uid: int,
        store_attachment: Callable[[ParsedAttachment], None],
    ) -> bool:
        if parsed.message_id == self.fail_on_message_id:
            raise RuntimeError("secret body content")
        self.ingest_codes.append(list(shipment_codes))
        is_new = parsed.message_id not in self.emails
        if is_new:
            self.emails[parsed.message_id] = parsed
        self.sources.add((folder, uidvalidity, uid))
        self.links.update((code, parsed.message_id) for code in shipment_codes)
        return is_new


class FakeSource:
    """Nguồn mail giả theo `MailSource` mới (`search_since`)."""

    def __init__(self) -> None:
        self.folders: dict[str, tuple[int, int, dict[int, EmailMessage]]] = {}
        self.current = ""
        self.searches: list[tuple[str, int]] = []
        self.fetched: list[tuple[str, int]] = []

    def add_folder(
        self, name: str, uidvalidity: int, uidnext: int, mails: dict[int, EmailMessage]
    ) -> None:
        self.folders[name] = (uidvalidity, uidnext, mails)

    def open_folder(self, folder: str) -> FolderStatus:
        if folder not in self.folders:
            raise FolderUnavailableError(folder)
        self.current = folder
        validity, uidnext, _ = self.folders[folder]
        return FolderStatus(uidvalidity=validity, uidnext=uidnext)

    def search_since(self, min_uid: int) -> list[int]:
        self.searches.append((self.current, min_uid))
        mails = self.folders[self.current][2]
        uids = sorted(u for u in mails if u >= min_uid)
        if not uids and mails:  # IMAP `N:*` luôn trả mail cuối
            uids = [max(mails)]
        return uids

    def fetch(self, uid: int) -> EmailMessage:
        self.fetched.append((self.current, uid))
        return self.folders[self.current][2][uid]


def _repo(fake: FakeRepository) -> IngestionRepository:
    return cast("IngestionRepository", fake)


def test_mail_without_code_is_stored_with_empty_codes(
    tmp_path: Path, make_message: MessageFactory
) -> None:
    """Mục 6.5: mail không mã vẫn ingest với danh sách mã rỗng."""
    repo, source = FakeRepository(), FakeSource()
    source.add_folder(
        "INBOX", 7, 3, {1: make_message(NO_CODE, "<a>"), 2: make_message("AE-11111 x", "<b>")}
    )

    [result] = sync_all(source, _repo(repo), ["INBOX"], tmp_path)

    assert result.ok
    assert (result.stored, result.stored_unassigned) == (2, 1)
    assert repo.ingest_codes == [[], ["AE-11111"]]
    assert repo.links == {("AE-11111", "<b>")}
    assert not hasattr(result, "skipped_no_code")


def test_search_is_not_subject_filtered(tmp_path: Path, make_message: MessageFactory) -> None:
    """Mục 6.3: tìm bằng `search_since(last_uid+1)`."""
    repo, source = FakeRepository(), FakeSource()
    source.add_folder("INBOX", 7, 2, {1: make_message(NO_CODE, "<a>")})

    sync_all(source, _repo(repo), ["INBOX"], tmp_path)

    assert source.searches == [("INBOX", 1)]


def test_cursor_saved_with_all_mail_flag(tmp_path: Path, make_message: MessageFactory) -> None:
    """Mục 6.6: con trỏ lưu `UIDNEXT-1` và `all_mail=True`."""
    repo, source = FakeRepository(), FakeSource()
    source.add_folder("INBOX", 7, 10, {1: make_message(NO_CODE, "<a>")})

    sync_all(source, _repo(repo), ["INBOX"], tmp_path)

    assert repo.state["INBOX"] == FolderSyncState(uidvalidity=7, last_uid=9, all_mail=True)


def test_legacy_cursor_is_not_used_to_resume(tmp_path: Path, make_message: MessageFactory) -> None:
    """Mục 6.2/9: `all_mail=False` thì quét lại từ UID 1, chỉ fetch UID chưa biết."""
    repo, source = FakeRepository(), FakeSource()
    source.add_folder(
        "INBOX",
        7,
        4,
        {
            1: make_message("AE-1 old", "<a>"),
            2: make_message("AE-2 old", "<b>"),
            3: make_message(NO_CODE, "<c>"),
        },
    )
    repo.state["INBOX"] = FolderSyncState(uidvalidity=7, last_uid=2, all_mail=False)
    repo.sources |= {("INBOX", 7, 1), ("INBOX", 7, 2)}

    sync_all(source, _repo(repo), ["INBOX"], tmp_path)

    assert source.searches == [("INBOX", 1)]
    assert source.fetched == [("INBOX", 3)]
    assert repo.state["INBOX"].all_mail is True

    source.fetched.clear()
    sync_all(source, _repo(repo), ["INBOX"], tmp_path)
    assert source.fetched == []


def test_resume_when_all_mail_true(tmp_path: Path, make_message: MessageFactory) -> None:
    """Mục 6.2: `all_mail=True` và uidvalidity khớp thì resume từ last_uid+1."""
    repo, source = FakeRepository(), FakeSource()
    source.add_folder(
        "INBOX", 7, 4, {1: make_message(NO_CODE, "<a>"), 3: make_message(NO_CODE, "<b>")}
    )
    repo.state["INBOX"] = FolderSyncState(uidvalidity=7, last_uid=2, all_mail=True)

    sync_all(source, _repo(repo), ["INBOX"], tmp_path)

    assert source.searches == [("INBOX", 3)]
    assert source.fetched == [("INBOX", 3)]


def test_uidvalidity_change_rescans_from_one(tmp_path: Path, make_message: MessageFactory) -> None:
    """Mục 6.2: uidvalidity đổi thì last_uid = 0, và UID đã biết của validity cũ không áp dụng."""
    repo, source = FakeRepository(), FakeSource()
    source.add_folder("INBOX", 8, 2, {1: make_message(NO_CODE, "<a>")})
    repo.state["INBOX"] = FolderSyncState(uidvalidity=7, last_uid=5, all_mail=True)
    repo.sources.add(("INBOX", 7, 1))

    sync_all(source, _repo(repo), ["INBOX"], tmp_path)

    assert source.searches == [("INBOX", 1)]
    assert source.fetched == [("INBOX", 1)]


def test_known_uids_skipped_without_full(tmp_path: Path, make_message: MessageFactory) -> None:
    """Mục 6.4: bỏ UID đã có trong `email_sources`, không fetch lại."""
    repo, source = FakeRepository(), FakeSource()
    source.add_folder(
        "INBOX", 7, 3, {1: make_message(NO_CODE, "<a>"), 2: make_message(NO_CODE, "<b>")}
    )
    repo.sources.add(("INBOX", 7, 1))

    sync_all(source, _repo(repo), ["INBOX"], tmp_path)

    assert source.fetched == [("INBOX", 2)]


def test_full_refetches_known_uids(tmp_path: Path, make_message: MessageFactory) -> None:
    """Mục 6.4: `--full` fetch lại cả UID đã biết."""
    repo, source = FakeRepository(), FakeSource()
    source.add_folder(
        "INBOX", 7, 3, {1: make_message(NO_CODE, "<a>"), 2: make_message(NO_CODE, "<b>")}
    )
    repo.sources.add(("INBOX", 7, 1))
    repo.state["INBOX"] = FolderSyncState(uidvalidity=7, last_uid=2, all_mail=True)

    sync_all(source, _repo(repo), ["INBOX"], tmp_path, full=True)

    assert source.searches == [("INBOX", 1)]
    assert source.fetched == [("INBOX", 1), ("INBOX", 2)]


def test_failed_mail_stops_folder_and_cursor_stays_before_it(
    tmp_path: Path, make_message: MessageFactory
) -> None:
    """Mục 9: mail lỗi dừng folder, con trỏ không vượt qua nó."""
    repo, source = FakeRepository(), FakeSource()
    source.add_folder(
        "INBOX",
        7,
        4,
        {
            1: make_message(NO_CODE, "<a>"),
            2: make_message(NO_CODE, "<bad>"),
            3: make_message(NO_CODE, "<c>"),
        },
    )
    repo.fail_on_message_id = "<bad>"

    [result] = sync_all(source, _repo(repo), ["INBOX"], tmp_path)

    assert result.failed_uid == 2
    assert not result.ok
    assert repo.state["INBOX"].last_uid == 1
    assert ("INBOX", 3) not in source.fetched


def test_unavailable_folder_does_not_block_others(
    tmp_path: Path, make_message: MessageFactory
) -> None:
    """Mục 8: tên không có trên server -> `unavailable`, folder khác vẫn chạy."""
    repo, source = FakeRepository(), FakeSource()
    source.add_folder("INBOX", 7, 2, {1: make_message(NO_CODE, "<a>")})

    results = sync_all(source, _repo(repo), ["Nope", "INBOX"], tmp_path)

    assert [(r.folder, r.unavailable) for r in results] == [("Nope", True), ("INBOX", False)]
    assert results[1].stored == 1


def test_same_message_in_two_folders_counts_once(
    tmp_path: Path, make_message: MessageFactory
) -> None:
    """Mục 9: cùng message_id ở hai folder: một mail mới, hai nguồn."""
    repo, source = FakeRepository(), FakeSource()
    source.add_folder("AE", 1, 2, {1: make_message(NO_CODE, "<same>")})
    source.add_folder("INBOX", 2, 2, {1: make_message(NO_CODE, "<same>")})

    results = sync_all(source, _repo(repo), ["AE", "INBOX"], tmp_path)

    assert [r.stored for r in results] == [1, 0]
    assert [r.already_present for r in results] == [0, 1]
    assert repo.sources == {("AE", 1, 1), ("INBOX", 2, 1)}


def _open(source: FakeSource) -> Callable[[], object]:
    @contextmanager
    def opener() -> Iterator[FakeSource]:
        yield source

    return opener


def test_run_sync_attaches_threads_once_after_all_folders(
    tmp_path: Path, make_message: MessageFactory
) -> None:
    """Mục 6.7: `attach_threads_to_shipments` gọi đúng một lần sau mọi folder."""
    repo, source = FakeRepository(), FakeSource()
    source.add_folder("INBOX", 7, 2, {1: make_message(NO_CODE, "<a>")})
    source.add_folder("AE", 1, 2, {1: make_message("AE-1 x", "<b>")})

    results = run_sync(_repo(repo), _open(source), ["INBOX", "AE"], tmp_path)  # type: ignore[arg-type]

    assert results is not None and len(results) == 2
    assert repo.attach_calls == 1
    assert repo.events.index("attach") < repo.events.index("release")
    assert len(source.fetched) == 2


def test_run_sync_attaches_even_when_a_folder_fails(
    tmp_path: Path, make_message: MessageFactory
) -> None:
    """Mục 6.7: gọi attach kể cả khi có folder lỗi."""
    repo, source = FakeRepository(), FakeSource()
    source.add_folder("INBOX", 7, 2, {1: make_message(NO_CODE, "<bad>")})
    source.add_folder("AE", 1, 2, {1: make_message("AE-1 x", "<b>")})
    repo.fail_on_message_id = "<bad>"

    results = run_sync(_repo(repo), _open(source), ["INBOX", "Missing", "AE"], tmp_path)  # type: ignore[arg-type]

    assert results is not None
    assert repo.attach_calls == 1


def test_result_model_has_stored_unassigned_default_zero() -> None:
    """Mục 6: `FolderSyncResult.stored_unassigned` mặc định 0."""
    assert FolderSyncResult(folder="x").stored_unassigned == 0

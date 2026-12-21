"""Test backfill header thread với repository và nguồn IMAP giả."""

from typing import cast

from falcon.backend.ingestion.backfill import backfill_thread_headers
from falcon.backend.ingestion.imap_client import FolderUnavailableError
from falcon.backend.ingestion.models import FolderStatus
from falcon.backend.ingestion.repository import IngestionRepository

Row = tuple[int, str, int, int]
Headers = dict[int, tuple[str, list[str]]]


class FakeRepo:
    def __init__(self, rows: list[Row]) -> None:
        self.rows = rows
        self.filled: dict[int, tuple[str, list[str]]] = {}

    def emails_missing_thread_headers(self) -> list[Row]:
        return [r for r in self.rows if r[0] not in self.filled]

    def set_thread_headers(self, email_id: int, in_reply_to: str, refs: list[str]) -> bool:
        if email_id in self.filled:
            return False
        self.filled[email_id] = (in_reply_to, refs)
        return True


class FakeSource:
    def __init__(
        self, folders: dict[str, tuple[int, Headers]], broken: frozenset[str] = frozenset()
    ) -> None:
        self.folders = folders
        self.broken = broken
        self.current = ""
        self.opened: list[str] = []
        self.fetched: list[tuple[str, list[int]]] = []

    def open_folder(self, folder: str) -> FolderStatus:
        self.opened.append(folder)
        if folder in self.broken:
            raise FolderUnavailableError(folder)
        self.current = folder
        return FolderStatus(uidvalidity=self.folders[folder][0], uidnext=999)

    def fetch_thread_headers(self, uids: list[int]) -> Headers:
        self.fetched.append((self.current, uids))
        headers = self.folders[self.current][1]
        return {uid: headers[uid] for uid in uids if uid in headers}


def _run(repo: FakeRepo, source: FakeSource, batch_size: int = 200):  # type: ignore[no-untyped-def]
    return backfill_thread_headers(cast("IngestionRepository", repo), source, batch_size)


def test_fills_and_second_run_is_noop() -> None:
    repo = FakeRepo([(1, "INBOX", 7, 10), (2, "INBOX", 7, 11)])
    source = FakeSource({"INBOX": (7, {10: ("<p@x>", ["<p@x>"]), 11: ("", [])})})
    assert _run(repo, source).updated == 2
    assert repo.filled[2] == ("", [])
    again = FakeSource({})
    assert _run(repo, again).updated == 0
    assert again.opened == []


def test_email_in_two_folders_fetched_once() -> None:
    repo = FakeRepo([(1, "INBOX", 7, 10), (1, "Sent Items", 3, 5)])
    source = FakeSource({"INBOX": (7, {10: ("", [])}), "Sent Items": (3, {5: ("", [])})})
    result = _run(repo, source)
    assert result.updated == 1
    assert [f for f, _ in source.fetched] == ["INBOX"]


def test_missing_uid_counts_missing_on_server() -> None:
    repo = FakeRepo([(1, "INBOX", 7, 10), (2, "INBOX", 7, 11)])
    result = _run(repo, FakeSource({"INBOX": (7, {10: ("", [])})}))
    assert (result.updated, result.missing_on_server) == (1, 1)


def test_stale_uidvalidity_is_skipped() -> None:
    repo = FakeRepo([(1, "INBOX", 7, 10)])
    source = FakeSource({"INBOX": (8, {10: ("", [])})})
    result = _run(repo, source)
    assert (result.updated, result.stale_uidvalidity, result.missing_on_server) == (0, 1, 0)
    assert source.fetched == []


def test_failed_folder_does_not_stop_others() -> None:
    repo = FakeRepo([(1, "Gone", 1, 1), (2, "INBOX", 7, 10)])
    source = FakeSource({"INBOX": (7, {10: ("", [])})}, broken=frozenset({"Gone"}))
    result = _run(repo, source)
    assert result.failed_folders == ["Gone"]
    assert result.updated == 1


def test_batches_by_size() -> None:
    repo = FakeRepo([(i, "INBOX", 7, i) for i in range(1, 6)])
    source = FakeSource({"INBOX": (7, {i: ("", []) for i in range(1, 6)})})
    _run(repo, source, batch_size=2)
    assert [len(u) for _, u in source.fetched] == [2, 2, 1]

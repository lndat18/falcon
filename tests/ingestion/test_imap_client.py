from datetime import date
from unittest.mock import MagicMock

import pytest

from falcon.backend.config import ImapConfig, SyncConfig
from falcon.backend.ingestion.imap_client import ImapClient


def _search_args(since: date | None) -> tuple[object, ...]:
    client = ImapClient(ImapConfig("host", 993, "user", "pass"), since=since)
    client._conn = MagicMock()
    client._conn.uid.return_value = ("OK", [b""])
    client.search_subject_since(1, "AE-")
    return tuple(client._conn.uid.call_args.args)


def test_search_adds_since_criterion() -> None:
    assert _search_args(date(2026, 9, 11))[-2:] == ("SINCE", "11-Sep-2026")


def test_search_without_since() -> None:
    assert "SINCE" not in _search_args(None)


@pytest.mark.parametrize(("raw", "expected"), [("2026-09-11", date(2026, 9, 11)), ("", None)])
def test_config_reads_sync_since(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: date | None
) -> None:
    monkeypatch.setenv("SYNC_SINCE", raw)
    assert SyncConfig.from_env().since == expected

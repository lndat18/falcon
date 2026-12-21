"""Test `resolve_folders`, cấu hình sync mới và `ImapClient.search_since`.

Nguồn: `unassigned_spec.md` mục 4 (cấu hình), 8 (Interface), 9 (biên).
"""

from datetime import date
from typing import cast
from unittest.mock import MagicMock

import pytest

from falcon.backend.config import ImapConfig, SyncConfig
from falcon.backend.ingestion.folders import FolderInfo, resolve_folders
from falcon.backend.ingestion.imap_client import ImapClient

EXCLUDE = ("Spam", "Trash", "Drafts")


def _info(name: str, *flags: str) -> FolderInfo:
    return FolderInfo(name=name, flags=frozenset(flags))


SERVER = [
    _info("AE"),
    _info("AES"),
    _info("Drafts", "\\drafts"),
    _info("INBOX"),
    _info("NOTI EXFRIEGHT"),
    _info("No Reply"),
    _info("Onhand "),
    _info("Sent Items", "\\sent"),
    _info("Spam", "\\junk"),
    _info("Trash", "\\trash"),
]


# --- resolve_folders (mục 4, 8) ---


def test_star_returns_server_order_minus_excluded() -> None:
    """Mục 4/8: `*` giữ thứ tự server, loại Spam/Trash/Drafts."""
    assert resolve_folders(("*",), SERVER, EXCLUDE) == [
        "AE",
        "AES",
        "INBOX",
        "NOTI EXFRIEGHT",
        "No Reply",
        "Onhand ",
        "Sent Items",
    ]


def test_star_keeps_trailing_space_verbatim() -> None:
    """Mục 4: tên folder `Onhand ` không bị strip khi dùng `*`."""
    assert "Onhand " in resolve_folders(("*",), SERVER, EXCLUDE)
    assert "Onhand" not in resolve_folders(("*",), SERVER, EXCLUDE)


def test_star_exclude_is_case_insensitive() -> None:
    """Mục 4: loại trừ so khớp tên không phân biệt hoa/thường."""
    available = [_info("INBOX"), _info("SPAM"), _info("trash"), _info("drafts")]
    assert resolve_folders(("*",), available, EXCLUDE) == ["INBOX"]


@pytest.mark.parametrize("flag", ["\\junk", "\\trash"])
def test_star_excludes_special_use_flags_even_with_other_name(flag: str) -> None:
    """Mục 4/9: cờ `\\Junk`/`\\Trash` bị loại dù tên lạ."""
    available = [_info("INBOX"), _info("Bulk Mail", flag, "\\hasnochildren")]
    assert resolve_folders(("*",), available, EXCLUDE) == ["INBOX"]


def test_star_with_empty_exclude_keeps_plain_folders() -> None:
    """Mục 8: `exclude` rỗng thì chỉ cờ \\trash/\\junk còn loại."""
    result = resolve_folders(("*",), SERVER, ())
    assert "Spam" not in result and "Trash" not in result  # cờ junk/trash
    assert "Drafts" in result


def test_star_has_no_duplicates() -> None:
    """Mục 8: không trùng lặp."""
    available = [_info("INBOX"), _info("INBOX"), _info("AE")]
    assert resolve_folders(("*",), available, EXCLUDE) == ["INBOX", "AE"]


def test_explicit_keeps_config_order() -> None:
    """Mục 8: tên tường minh giữ thứ tự cấu hình."""
    assert resolve_folders(("Sent Items", "INBOX"), SERVER, EXCLUDE) == ["Sent Items", "INBOX"]


def test_explicit_excluded_name_is_dropped() -> None:
    """Mục 4: loại trừ thắng tên tường minh."""
    assert resolve_folders(("INBOX", "Spam", "trash"), SERVER, EXCLUDE) == ["INBOX"]


def test_explicit_unknown_name_is_returned() -> None:
    """Mục 8: tên không có trên server vẫn trả lại để sync báo `unavailable`."""
    assert resolve_folders(("INBOX", "Nope"), SERVER, EXCLUDE) == ["INBOX", "Nope"]


def test_explicit_has_no_duplicates() -> None:
    """Mục 8: không trùng lặp."""
    assert resolve_folders(("INBOX", "AE", "INBOX"), SERVER, EXCLUDE) == ["INBOX", "AE"]


def test_explicit_junk_flag_not_excluded_by_flag() -> None:
    """Mục 4: cờ chỉ áp dụng cho `*`; tên tường minh chỉ bị loại theo `exclude`."""
    available = [_info("Bulk", "\\junk")]
    assert resolve_folders(("Bulk",), available, EXCLUDE) == ["Bulk"]


def test_empty_inputs_do_not_raise() -> None:
    """Mục 8: không ném lỗi."""
    assert resolve_folders(("*",), [], EXCLUDE) == []
    assert resolve_folders((), SERVER, EXCLUDE) == []


def test_folder_info_is_frozen() -> None:
    """Mục 8: `FolderInfo` frozen."""
    info = _info("INBOX")
    with pytest.raises(ValueError):  # noqa: PT011 - pydantic ValidationError
        info.name = "x"  # type: ignore[misc]


# --- SyncConfig (mục 4, 8) ---


def _clear(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("SYNC_FOLDERS", "SYNC_EXCLUDE_FOLDERS", "SYNC_SINCE"):
        monkeypatch.delenv(name, raising=False)


def test_sync_config_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mục 4: mặc định `*` và loại Spam,Trash,Drafts."""
    _clear(monkeypatch)
    cfg = SyncConfig.from_env()
    assert cfg.folders == ("*",)
    assert cfg.exclude_folders == ("Spam", "Trash", "Drafts")


def test_sync_config_explicit_folders_are_stripped(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mục 4: danh sách tường minh vẫn strip."""
    _clear(monkeypatch)
    monkeypatch.setenv("SYNC_FOLDERS", " INBOX , Sent Items ,")
    assert SyncConfig.from_env().folders == ("INBOX", "Sent Items")


def test_sync_config_exclude_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mục 4/8: `SYNC_EXCLUDE_FOLDERS` phân cách dấu phẩy."""
    _clear(monkeypatch)
    monkeypatch.setenv("SYNC_EXCLUDE_FOLDERS", "Spam, Old")
    assert SyncConfig.from_env().exclude_folders == ("Spam", "Old")


# --- ImapClient (mục 6.3, 8) ---


def _client() -> ImapClient:
    client = ImapClient(ImapConfig("host", 993, "user", "pass"), since=date(2026, 9, 11))
    client._conn = MagicMock()
    return client


def test_search_since_has_no_subject_criterion() -> None:
    """Mục 6.3: `UID SEARCH UID n:* [SINCE d]`, không còn SUBJECT."""
    client = _client()
    conn = cast("MagicMock", client._conn)
    conn.uid.return_value = ("OK", [b"3 1 2"])

    uids = client.search_since(5)

    args = tuple(conn.uid.call_args.args)
    assert "SUBJECT" not in args
    assert "5:*" in args
    assert args[-2:] == ("SINCE", "11-Sep-2026")
    assert uids == [1, 2, 3]


def test_search_since_without_since_date() -> None:
    """Mục 6.3: không có `SYNC_SINCE` thì không có SINCE."""
    client = ImapClient(ImapConfig("host", 993, "user", "pass"))
    client._conn = MagicMock()
    client._conn.uid.return_value = ("OK", [b""])
    assert client.search_since(1) == []
    assert "SINCE" not in tuple(client._conn.uid.call_args.args)


def test_list_folder_infos_parses_flags_and_verbatim_names() -> None:
    """Mục 8: `list_folder_infos` trả cờ chữ thường, tên nguyên văn (giữ dấu cách cuối)."""
    client = _client()
    conn = cast("MagicMock", client._conn)
    conn.list.return_value = (
        "OK",
        [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren \\Junk) "/" "Spam"',
            b'(\\HasNoChildren) "/" "Onhand "',
        ],
    )

    infos = {f.name: f for f in client.list_folder_infos()}

    assert set(infos) == {"INBOX", "Spam", "Onhand "}
    assert infos["Spam"].flags >= {"\\junk"}
    assert all(flag == flag.lower() for f in infos.values() for flag in f.flags)

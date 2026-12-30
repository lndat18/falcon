"""Thêm/xóa một mục trong `config/parties.toml` khi user duyệt nhãn (`parties_edit_spec.md`).

`entry_for` và `plan_auto_add` là hàm thuần. `add_party_entry` / `remove_party_entry` đọc-sửa-ghi
file bằng `tomlkit` (giữ comment, thứ tự, định dạng) và ghi nguyên tử. Bước 3 (bảng tra trong
PostgreSQL) chỉ thay hai hàm này.
"""

import contextlib
import os
import re
import stat
import tempfile
import threading
import tomllib
from pathlib import Path
from typing import Any, Literal

import tomlkit
from pydantic import BaseModel, ConfigDict, field_validator

from falcon.backend.shipments.parties import (
    DEFAULT_PARTIES_PATH,
    INTERNAL_DOMAINS,
    Channel,
    load_party_directory,
)

PUBLIC_EMAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "yahoo.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "msn.com",
        "icloud.com",
        "me.com",
        "aol.com",
        "qq.com",
        "163.com",
        "126.com",
        "proton.me",
        "protonmail.com",
    }
)
"""Domain email công cộng: nhiều người không liên quan dùng chung nên chỉ thêm theo địa chỉ."""

_ADDRESS = re.compile(r"^[^@\s]+@([^@\s.]+(?:\.[^@\s.]+)+)$")
_lock = threading.Lock()
"""Một khóa cho đọc-sửa-ghi trong tiến trình web (spec mục 8: một user, một web)."""


class PartyEditError(Exception):
    """Lỗi sửa bảng tra."""


class InvalidEntryError(PartyEditError, ValueError):
    """Địa chỉ sai dạng hoặc thuộc Baylink."""


class AlreadyKnownError(PartyEditError):
    """Khóa đã có nhóm trong bảng tra."""

    def __init__(self, existing: Channel) -> None:
        """Ghi lại nhóm đang giữ khóa."""
        super().__init__(f"already in group {existing.value}")
        self.existing = existing


class PartyEntry(BaseModel):
    """Một mục của bảng tra: domain hoặc địa chỉ, thuộc một nhóm."""

    model_config = ConfigDict(frozen=True)

    kind: Literal["domain", "address"]
    value: str
    party: Channel

    def __init__(self, *, kind: Literal["domain", "address"], value: str, party: Channel) -> None:
        """Tạo mục; khai báo kiểu tường minh để mypy bắt `kind` sai."""
        super().__init__(kind=kind, value=value, party=party)

    @field_validator("value")
    @classmethod
    def _normalize(cls, value: str) -> str:
        return value.strip().lower()


class AutoPlan(BaseModel):
    """Việc cần làm với các địa chỉ lạ của một email đã có nhãn."""

    model_config = ConfigDict(frozen=True)

    status: Literal["none", "add", "ask"]
    entries: list[PartyEntry]


def entry_for(address: str, party: Channel) -> PartyEntry:
    """Quy một địa chỉ lạ ra khóa của bảng tra: domain, hoặc địa chỉ nếu domain công cộng.

    Args:
        address: Địa chỉ email.
        party: Nhóm của khóa.

    Returns:
        `PartyEntry` đã chuẩn hóa (chữ thường, bỏ khoảng trắng hai đầu).

    Raises:
        InvalidEntryError: Địa chỉ sai dạng hoặc domain thuộc Baylink.

    """
    lowered = address.strip().lower()
    match = _ADDRESS.match(lowered)
    if match is None:
        raise InvalidEntryError(f"Invalid address: {address!r}")
    domain = match.group(1)
    if any(domain == known or domain.endswith(f".{known}") for known in INTERNAL_DOMAINS):
        raise InvalidEntryError("Baylink domains are not added to the lookup table")
    if domain in PUBLIC_EMAIL_DOMAINS:
        return PartyEntry(kind="address", value=lowered, party=party)
    return PartyEntry(kind="domain", value=domain, party=party)


def plan_auto_add(unknown_addresses: list[str], party: Channel) -> AutoPlan:
    """Quyết định tự thêm hay hỏi cho các địa chỉ lạ của một email.

    Args:
        unknown_addresses: Địa chỉ lạ của email (`EmailGroup.unknown_addresses`).
        party: Nhóm user đã chọn cho email.

    Returns:
        `none` khi không còn khóa; `add` khi đúng một khóa và nhóm khác `internal`;
        còn lại `ask` với mọi khóa.

    """
    entries: list[PartyEntry] = []
    for address in unknown_addresses:
        try:
            entry = entry_for(address, party)
        except InvalidEntryError:
            continue
        if entry not in entries:
            entries.append(entry)
    if not entries:
        return AutoPlan(status="none", entries=[])
    if len(entries) == 1 and party is not Channel.INTERNAL:
        return AutoPlan(status="add", entries=entries)
    return AutoPlan(status="ask", entries=entries)


def parties_path(path: Path | None = None) -> Path:
    """Đường dẫn `parties.toml`: tham số, rồi `PARTIES_FILE`, rồi `config/parties.toml`."""
    return path or Path(os.environ.get("PARTIES_FILE") or DEFAULT_PARTIES_PATH)


def _probe_address(entry: PartyEntry) -> str:
    return entry.value if entry.kind == "address" else f"probe@{entry.value}"


def _array_key(entry: PartyEntry) -> str:
    return "domains" if entry.kind == "domain" else "addresses"


def _is_multiline(array: Any) -> bool:
    return "\n" in array.as_string()


def _write_atomic(path: Path, text: str) -> None:
    """Ghi vào file tạm cùng thư mục rồi `os.replace`; giữ quyền (và chủ nếu được)."""
    tomllib.loads(text)  # không bao giờ ghi file hỏng
    existing = path.stat() if path.exists() else None
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        mode = stat.S_IMODE(existing.st_mode) if existing else 0o644
        tmp.chmod(mode)
        if existing:
            with contextlib.suppress(OSError):
                os.chown(tmp, existing.st_uid, existing.st_gid)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _read_document(path: Path) -> Any:
    if not path.is_file():
        return tomlkit.document()
    return tomlkit.parse(path.read_text(encoding="utf-8"))


def add_party_entry(
    entry: PartyEntry, *, path: Path | None = None, note: str | None = None
) -> None:
    """Thêm một mục vào bảng tra, giữ nguyên phần còn lại của file.

    Args:
        entry: Mục cần thêm.
        path: File bảng tra; mặc định như `load_party_directory`.
        note: Comment cùng dòng. Chỉ ghi khi mảng đích là mảng nhiều dòng hoặc đang rỗng
            (mảng một dòng đã có phần tử thì bỏ qua để không đổi dòng cũ).

    Raises:
        AlreadyKnownError: Khóa đã có nhóm (kể cả qua domain cha).
        OSError: Không ghi được file.

    """
    file = parties_path(path)
    with _lock:
        existing = load_party_directory(file).channel_of(_probe_address(entry))
        if existing is not None:
            raise AlreadyKnownError(existing)
        doc = _read_document(file)
        section = entry.party.value
        if section not in doc:
            if len(doc):
                doc.add(tomlkit.nl())
            doc.add(section, tomlkit.table())
        table = doc[section]
        key = _array_key(entry)
        if key not in table:
            table[key] = tomlkit.array()
        array = table[key]
        if note and (len(array) == 0 or _is_multiline(array)):
            array.multiline(True)
            array.add_line(entry.value, comment=note)
        else:
            array.append(entry.value)
        _write_atomic(file, tomlkit.dumps(doc))


def remove_party_entry(entry: PartyEntry, *, path: Path | None = None) -> bool:
    """Xóa đúng mục khớp (loại, giá trị, nhóm), kể cả comment cùng dòng.

    Args:
        entry: Mục cần xóa.
        path: File bảng tra; mặc định như `load_party_directory`.

    Returns:
        `True` nếu đã xóa; `False` nếu không có mục khớp (file không đổi).

    Raises:
        OSError: Không ghi được file.

    """
    file = parties_path(path)
    with _lock:
        if not file.is_file():
            return False
        doc = _read_document(file)
        table = doc.get(entry.party.value)
        array = table.get(_array_key(entry)) if table is not None else None
        if array is None:
            return False
        for index, value in enumerate(array):
            if str(value).strip().lower() == entry.value:
                del array[index]
                _write_atomic(file, tomlkit.dumps(doc))
                return True
        return False

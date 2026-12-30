"""Rubric phân loại email: định dạng, kiểm tra, lưu và đọc (`rubric_spec.md` mục 3, 4).

Rubric là file markdown có front matter, do Sonnet viết từ nhãn dev và Haiku đọc khi phân loại. Kiểm
tra bằng code trước khi ghi: khuôn mã luật, độ dài và không chứa tên hay domain khách. Mọi hàm trừ
`next_version`, `save_rubric`, `load_rubric` là hàm thuần. Thông điệp lỗi không chép nội dung email.
"""

import os
import re
import tempfile
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError

from falcon.backend.shipments.models import EmailView
from falcon.backend.shipments.parties import INTERNAL_DOMAINS, PartyDirectory
from falcon.backend.shipments.parties_edit import PUBLIC_EMAIL_DOMAINS

RULE_ID = re.compile(r"^### (R\d+) \[(shipper|agency|airline|warehouse|trucker|internal|any)\] ")
MAX_RUBRIC_CHARS = 24_000  # ~6k token

_RULE_LIKE = re.compile(r"^###\s*R\d")
"""Dòng có vẻ là luật; dòng nào khớp mà sai khuôn `RULE_ID` là lỗi."""
_FILE_NAME = re.compile(r"^v(\d{3,})\.md$")
_VERSION = re.compile(r"^v(\d{3,})$")
_FRONT_MATTER = "---"
_NULLS = frozenset({"", "null", "~", "none"})
_MIN_NAME_CHARS = 4
_COMMON_NAME_WORDS = frozenset(
    {
        # Từ chung trong tên hiển thị, không phải tên khách; gồm cả tên nhóm vì rubric cần dùng.
        "team",
        "cargo",
        "logistics",
        "export",
        "exports",
        "import",
        "imports",
        "shipper",
        "agency",
        "agent",
        "airline",
        "airlines",
        "warehouse",
        "trucker",
        "trucking",
        "internal",
        "baylink",
        "freight",
        "booking",
        "bookings",
        "customer",
        "service",
        "services",
        "support",
        "operations",
        "sales",
        "info",
        "admin",
        "dispatch",
        "accounting",
        "accounts",
        "account",
        "billing",
        "express",
        "global",
        "international",
        "airport",
        "pickup",
        "delivery",
        "group",
        "company",
        "transport",
        "office",
        "desk",
        "manager",
        "department",
        "noreply",
        "reply",
        # Chữ thường gặp trong tên hiển thị của hộp thư chung/hệ thống (đo 2026-12-25: rubric v001
        # bị chặn vì "email", "from", "forward", "docs", "shipping").
        "email",
        "mail",
        "from",
        "forward",
        "docs",
        "documents",
        "documentation",
        "shipping",
        "notification",
        "notifications",
        "system",
        "general",
        "contact",
        "solutions",
        "trading",
        "worldwide",
        "limited",
        "private",
        # Tên nước/vùng: rubric được nói nước đến, không phải tên khách.
        "india",
        "china",
        "vietnam",
        "korea",
        "japan",
        "thailand",
        "singapore",
        "taiwan",
        "germany",
        "france",
        "canada",
        "mexico",
        "brazil",
        "america",
        "europe",
        "asia",
        "united",
        "states",
        "kingdom",
    }
)


class RubricMeta(BaseModel):
    """Front matter của rubric."""

    version: str  # "v001"
    parent: str | None
    created: datetime
    model: str
    dev_shipments: int
    dev_emails: int


class Rubric(BaseModel):
    """Rubric đã tách front matter."""

    meta: RubricMeta
    body: str  # markdown sau front matter
    rule_ids: list[str]  # theo thứ tự xuất hiện


class RubricError(ValueError):
    """Rubric không đạt kiểm tra; thông điệp nêu lý do, không chép nội dung email."""


def parse_rubric(text: str) -> Rubric:
    """Tách front matter và mã luật của một file rubric.

    Args:
        text: Nội dung file.

    Returns:
        Rubric; `rule_ids` gồm các dòng khớp `RULE_ID`.

    Raises:
        RubricError: Không có front matter, thiếu trường hoặc sai kiểu.

    """
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != _FRONT_MATTER:
        raise RubricError("Thiếu front matter (dòng đầu phải là ---)")
    end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == _FRONT_MATTER), None)
    if end is None:
        raise RubricError("Front matter không có dòng --- đóng")
    fields: dict[str, str | None] = {}
    for number, line in enumerate(lines[1:end], start=2):
        key, sep, value = line.partition(":")
        if not sep:
            if line.strip():
                raise RubricError(f"Dòng front matter sai dạng (dòng {number})")
            continue
        value = value.split(" #", 1)[0].strip().strip("\"'")
        fields[key.strip()] = None if value.lower() in _NULLS else value
    try:
        meta = RubricMeta.model_validate(fields)
    except ValidationError as exc:
        names = ", ".join(str(err["loc"][0]) for err in exc.errors() if err["loc"])
        raise RubricError(f"Front matter thiếu trường hoặc sai kiểu: {names}") from None
    body = "".join(lines[end + 1 :])
    return Rubric(meta=meta, body=body, rule_ids=_rule_ids(body))


def validate_rubric(
    rubric: Rubric, forbidden: Iterable[str], previous: Rubric | None = None
) -> None:
    """Kiểm tra rubric theo `rubric_spec.md` mục 4.

    Args:
        rubric: Rubric cần kiểm tra.
        forbidden: Tên, địa chỉ, domain khách không được xuất hiện (không phân biệt hoa thường).
        previous: Version trước; có thì kiểm tra không dùng lại mã đã xóa ở đó.

    Raises:
        RubricError: Lỗi đầu tiên gặp, kèm lý do.

    """
    if not _VERSION.match(rubric.meta.version):
        raise RubricError(f"version sai dạng vNNN: {rubric.meta.version!r}")
    for number, line in enumerate(rubric.body.splitlines(), start=1):
        if _RULE_LIKE.match(line) and not RULE_ID.match(line):
            raise RubricError(f"Dòng luật sai khuôn '### R<số> [nhóm] tên' (dòng {number} body)")
    ids = _rule_ids(rubric.body)
    if not ids:
        raise RubricError("Rubric không có luật nào")
    duplicates = sorted({rule for rule in ids if ids.count(rule) > 1})
    if duplicates:
        raise RubricError(f"Mã luật trùng: {', '.join(duplicates)}")
    if previous is not None:
        reused = sorted(set(ids) & _deleted_ids(previous), key=_rule_number)
        if reused:
            raise RubricError(f"Dùng lại mã đã xóa ở {previous.meta.version}: {', '.join(reused)}")
    if len(rubric.body) > MAX_RUBRIC_CHARS:
        raise RubricError(f"Rubric dài {len(rubric.body)} ký tự, tối đa {MAX_RUBRIC_CHARS}")
    found = _find_forbidden(rubric.body, forbidden)
    if found:
        raise RubricError(f"Rubric chứa tên/domain khách: {', '.join(found)}")


def forbidden_terms(emails: Sequence[EmailView], directory: PartyDirectory) -> set[str]:
    """Tên, địa chỉ, domain khách mà rubric không được chép.

    Gồm địa chỉ và domain trong From/To/Cc, mọi mục bảng tra, và từng từ của tên hiển thị (từ
    `_MIN_NAME_CHARS` ký tự, bỏ từ chung). Loại domain Baylink và domain công cộng.

    Args:
        emails: Email đưa cho Sonnet (hoặc rộng hơn).
        directory: Bảng tra.

    Returns:
        Tập chuỗi viết thường.

    """
    terms: set[str] = set()
    for email in emails:
        for address in [email.from_addr, *email.to_addrs, *email.cc_addrs]:
            terms |= _address_terms(address)
        for name in [email.from_name, *email.to_names, *email.cc_names]:
            terms |= _name_terms(name)
    for key in [*directory.domains, *directory.addresses]:
        terms |= _address_terms(key) if "@" in key else _domain_terms(key)
    return terms


def next_version(folder: Path) -> str:
    """Version kế tiếp trong thư mục rubric: `v001` khi chưa có, ngược lại lớn nhất + 1."""
    numbers = [0]
    if folder.is_dir():
        for path in folder.iterdir():
            match = _FILE_NAME.match(path.name)
            if match:
                numbers.append(int(match.group(1)))
    return format_version(max(numbers) + 1)


def format_version(number: int) -> str:
    """`3` → `v003`."""
    return f"v{number:03d}"


def version_number(version: str) -> int:
    """`v003` → `3`.

    Raises:
        RubricError: Không đúng dạng `vNNN`.

    """
    match = _VERSION.match(version)
    if match is None:
        raise RubricError(f"Version sai dạng vNNN: {version!r}")
    return int(match.group(1))


def render_rubric(meta: RubricMeta, body: str) -> str:
    """Nội dung file rubric: front matter rồi body."""
    created = meta.created.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    head = (
        f"version: {meta.version}\n"
        f"parent: {meta.parent or 'null'}\n"
        f"created: {created}\n"
        f"model: {meta.model}\n"
        f"dev_shipments: {meta.dev_shipments}\n"
        f"dev_emails: {meta.dev_emails}\n"
    )
    ending = "" if body.endswith("\n") else "\n"
    return f"{_FRONT_MATTER}\n{head}{_FRONT_MATTER}\n{body}{ending}"


def save_rubric(rubric: Rubric, folder: Path) -> Path:
    """Ghi `<folder>/<version>.md` nguyên tử (file tạm rồi đổi tên), không ghi đè.

    Returns:
        Đường dẫn file đã ghi.

    Raises:
        FileExistsError: File version này đã có.
        OSError: Không ghi được; không để lại file dở.

    """
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{rubric.meta.version}.md"
    if target.exists():
        raise FileExistsError(target)
    fd, tmp_name = tempfile.mkstemp(dir=folder, prefix=f".{target.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(render_rubric(rubric.meta, rubric.body))
        if target.exists():  # lần kiểm tra cuối ngay trước khi đổi tên
            raise FileExistsError(target)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return target


def load_rubric(folder: Path, version: str) -> Rubric:
    """Đọc và kiểm tra định dạng `<folder>/<version>.md` (không kiểm tên khách).

    Raises:
        FileNotFoundError: Không có file.
        RubricError: Nội dung sai định dạng.

    """
    path = folder / f"{version}.md"
    rubric = parse_rubric(path.read_text(encoding="utf-8"))
    validate_rubric(rubric, ())
    return rubric


def _rule_ids(body: str) -> list[str]:
    return [match.group(1) for line in body.splitlines() if (match := RULE_ID.match(line))]


def _rule_number(rule: str) -> int:
    return int(rule[1:])


def _deleted_ids(previous: Rubric) -> set[str]:
    """Mã R<k> với k ≤ mã lớn nhất của `previous` mà không có trong `previous`."""
    present = set(previous.rule_ids)
    top = max((_rule_number(rule) for rule in present), default=0)
    return {f"R{k}" for k in range(1, top + 1)} - present


def _find_forbidden(body: str, forbidden: Iterable[str]) -> list[str]:
    lowered = body.lower()
    found: set[str] = set()
    for term in forbidden:
        needle = term.strip().lower()
        if not needle:
            continue
        if "@" in needle or "." in needle:
            hit = needle in lowered
        else:  # tên: so theo từ để "Dang" không khớp "dangerous"
            hit = re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", lowered) is not None
        if hit:
            found.add(needle)
    return sorted(found)


def _is_excluded_domain(domain: str) -> bool:
    internal = any(domain == known or domain.endswith(f".{known}") for known in INTERNAL_DOMAINS)
    return internal or domain in PUBLIC_EMAIL_DOMAINS


def _domain_terms(domain: str) -> set[str]:
    cleaned = domain.strip().lower()
    return set() if not cleaned or _is_excluded_domain(cleaned) else {cleaned}


def _address_terms(address: str) -> set[str]:
    cleaned = address.strip().lower()
    if "@" not in cleaned:
        return set()
    domain = cleaned.rsplit("@", 1)[1]
    if any(domain == known or domain.endswith(f".{known}") for known in INTERNAL_DOMAINS):
        return set()
    return {cleaned} | _domain_terms(domain)


def _name_terms(name: str) -> set[str]:
    if "@" in name:  # tên hiển thị là địa chỉ: đã tính ở `_address_terms`
        return set()
    words = re.findall(r"[^\W\d_]+", name.lower())
    return {
        word for word in words if len(word) >= _MIN_NAME_CHARS and word not in _COMMON_NAME_WORDS
    }

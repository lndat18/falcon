"""Rút gọn chữ ký email thành vài trường quan trọng: tên, công ty, email, điện thoại, địa chỉ.

Quy tắc đã chốt với người dùng:
- Giữ tên, công ty, email, điện thoại.
- Nhân viên Baylink: bỏ địa chỉ (đó là văn phòng, không phải nơi pickup).
- Người ngoài (shipper, agent, hãng bay): giữ cả địa chỉ, vì chữ ký của shipper thường chứa
  địa chỉ kho cần cho trucker.
"""

import re

from pydantic import BaseModel

from falcon.backend.shipments.parties import INTERNAL_DOMAINS

_MAX_FIELD_LINE = 80
_COMPANY = re.compile(
    r"\b(?:INC|LLC|LLP|LTD|PVT|CORP|CORPORATION|CO|COMPANY|GROUP|GMBH)\b\.?",
    re.IGNORECASE,
)
_PHONE = re.compile(
    r"\b(?:Tel|Phone|Ph|Mobile|Cell|Direct|Office|O|M|T|P)\s*#?\s*[:.]\s*"
    r"(\+?\(?\d[\d\s\-().]{7,}\d)",
    re.IGNORECASE,
)
_US_ZIP_LINE = re.compile(r"\b[A-Z]{2}\s+\d{5}(?:-\d{4})?\b")
_STREET_LINE = re.compile(
    r"^\s*\d+\s+\S.*\b(?:Ave|Avenue|St|Street|Rd|Road|Blvd|Parkway|Pkwy|Way|Dr|Drive|Lane|Ln)\b",
    re.IGNORECASE,
)


class Signature(BaseModel):
    """Các trường quan trọng của một chữ ký."""

    name: str
    email: str
    company: str | None = None
    phone: str | None = None
    address: str | None = None


def is_internal(address: str, internal_addresses: frozenset[str] = frozenset()) -> bool:
    """Địa chỉ này là của nhân viên Baylink hay không.

    Args:
        address: Địa chỉ email người gửi.
        internal_addresses: Địa chỉ riêng lẻ coi là nội bộ dù không thuộc domain Baylink
            (ví dụ nhân viên dùng Gmail).

    Returns:
        `True` nếu thuộc domain nội bộ hoặc nằm trong `internal_addresses`.

    """
    lowered = address.strip().lower()
    return lowered in internal_addresses or lowered.rsplit("@", 1)[-1] in INTERNAL_DOMAINS


def extract_signature(block: str, from_name: str, from_addr: str) -> Signature:
    """Tìm các trường quan trọng trong khối chữ ký.

    Tên và email lấy từ header của thư (đáng tin hơn đoán từ chữ). Công ty, điện thoại và
    địa chỉ tìm trong `block`; không thấy thì để `None`.

    Args:
        block: Khối dòng lặp ở cuối thư (chữ ký cùng disclaimer, nếu có).
        from_name: Tên hiển thị của người gửi.
        from_addr: Địa chỉ email người gửi.

    Returns:
        `Signature` đã điền các trường tìm được.

    """
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    return Signature(
        name=_display_name(from_name, from_addr),
        email=from_addr,
        company=_find_company(lines),
        phone=_find_phone(lines),
        address=_find_address(lines),
    )


def format_signature(signature: Signature, *, include_address: bool) -> str:
    """Ghép các trường thành một dòng, ví dụ `Ann | Baylink Shipping Inc. | a@x.com | 1-646-...`.

    Args:
        signature: Kết quả của `extract_signature`.
        include_address: Có thêm địa chỉ hay không (False với nhân viên Baylink).

    Returns:
        Một dòng chữ, các trường ngăn cách bằng ` | `.

    """
    parts = [signature.name, signature.company, signature.email, signature.phone]
    if include_address:
        parts.append(signature.address)
    return " | ".join(part for part in parts if part)


def _display_name(from_name: str, from_addr: str) -> str:
    """Tên hiển thị; nếu header chỉ có địa chỉ email thì dựng từ phần trước `@`."""
    name = from_name.strip()
    if name and "@" not in name:
        return name
    local = from_addr.split("@", 1)[0]
    return " ".join(local.replace(".", " ").replace("_", " ").split()).title()


def _find_company(lines: list[str]) -> str | None:
    for line in lines:
        if len(line) <= _MAX_FIELD_LINE and _COMPANY.search(line) and "@" not in line:
            # Bỏ phần đuôi như "~ IATA# 0111860" ngăn cách bằng "~" hoặc hai dấu cách.
            company = re.split(r"\s*~|\s{2,}", line)[0].strip()
            return company.title() if company.isupper() else company
    return None


def _find_phone(lines: list[str]) -> str | None:
    for line in lines:
        match = _PHONE.search(line)
        if match and "fax" not in line.lower():
            return " ".join(match.group(1).split())
    return None


def _find_address(lines: list[str]) -> str | None:
    for index, line in enumerate(lines):
        if len(line) > _MAX_FIELD_LINE or not _US_ZIP_LINE.search(line):
            continue
        previous = lines[index - 1] if index else ""
        street = previous if _STREET_LINE.match(previous) else ""
        return ", ".join(part for part in (street, line) if part)
    return None

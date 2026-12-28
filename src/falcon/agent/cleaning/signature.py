"""Tách khối chữ ký và dựng dòng chữ ký rút gọn (`cleaning_spec.md` mục 4.4, 5, 9).

Code chỉ tìm khối; các trường trong khối do LLM rút (`signature_llm`) rồi code kiểm tra lại.
"""

import hashlib
import re

from falcon.backend.shipments.models import SignatureFields
from falcon.backend.shipments.parties import INTERNAL_DOMAINS

_CLOSER = re.compile(
    r"\s*(?:(?:best|kind|warm)\s+regards|regards|thanks(?:\s*(?:&|and)\s*regards)?"
    r"|thank\s+you|sincerely|cheers|best|b\.?\s?rgds|rgds)\s*[,.!:]*\s*",
    re.IGNORECASE,
)
_SIGN = re.compile(
    r"\b(?:INC|LLC|LLP|LTD|PVT|CORP|CORPORATION|CO|COMPANY|GROUP|GMBH)\b"
    r"|[\w.+-]+@[\w-]+\.\w+|\bwww\.|https?://"
    r"|\+\d[\d\s\-().]{7,}\d|\(?\b\d{3}\)?[\s\-.]\d{3}[\s\-.]\d{4}\b"
    r"|\b(?:Tel|Phone|Ph|Mobile|Cell|Direct)\b\s*#?\s*[:.]\s*\+?\(?\d",
    re.IGNORECASE,
)
# Dòng sau câu chào mà vẫn là nội dung thư: phải ở lại thân.
_CONTENT = re.compile(
    r"\d\s*(?:in|inch(?:es)?|cm|mm|lbs?|kgs?|pallets?|plts?|pcs|ctns?|cartons?|skids?|crates?"
    r"|box(?:es)?)\b"
    r"|\d\s*[x*]\s*\d|\$\s?\d|\bUSD\s?\d|\d\s?USD\b"
    r"|\b\d{1,2}:\d{2}\b|\b\d{1,2}\s?[ap]\.?m\b"
    r"|^\s*P\.?\s?S\b|\?\s*$|\b(?:please|pls|kindly)\b",
    re.IGNORECASE,
)
_PHONE_LABEL = re.compile(r"fax|tel|phone|mobile|cell|direct|office|\b[mtp]\s*:", re.IGNORECASE)


def is_internal(address: str, internal_addresses: frozenset[str] = frozenset()) -> bool:
    """Địa chỉ này là của nhân viên Baylink hay không.

    Args:
        address: Địa chỉ email người gửi.
        internal_addresses: Địa chỉ riêng lẻ coi là nội bộ dù không thuộc domain nội bộ
            (ví dụ nhân viên dùng Gmail).

    Returns:
        `True` nếu thuộc domain nội bộ hoặc nằm trong `internal_addresses`.

    """
    lowered = address.strip().lower()
    return lowered in internal_addresses or lowered.rsplit("@", 1)[-1] in INTERNAL_DOMAINS


def split_signature(body: str) -> tuple[str, str]:
    """Tách `(thân, khối chữ ký)` tại câu chào cuối cùng có dấu hiệu chữ ký phía sau.

    Dòng phía sau có số đo, tiền, giờ hẹn, câu hỏi hay lời đề nghị vẫn nằm trong thân.

    Args:
        body: Phần viết mới của một email.

    Returns:
        Khối rỗng nếu không cắt được.

    """
    lines = body.splitlines()
    for index in range(len(lines) - 1, -1, -1):
        if not _CLOSER.fullmatch(lines[index]):
            continue
        rest = lines[index + 1 :]
        if any(_SIGN.search(line) for line in rest):
            content = [line for line in rest if _CONTENT.search(line)]
            block = [lines[index], *(line for line in rest if not _CONTENT.search(line))]
            return "\n".join([*lines[:index], *content]).strip(), "\n".join(block).strip()
    return body.strip(), ""


def block_key(from_addr: str, block: str) -> str:
    """Khóa lưu kết quả của một khối: hash của địa chỉ gửi và khối đã chuẩn hóa khoảng trắng."""
    text = f"{from_addr.strip().lower()}\n{' '.join(block.split())}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def verify_fields(fields: SignatureFields, block: str) -> SignatureFields:
    """Bỏ trường không nằm nguyên văn trong khối (model bịa) và số fax.

    Args:
        fields: Kết quả model trả về.
        block: Khối đã gửi cho model.

    Returns:
        Bản chỉ còn các trường kiểm chứng được.

    """
    haystack = _squash(block)
    kept = {
        key: value
        for key, value in fields.model_dump().items()
        if value and _squash(value) and _squash(value) in haystack
    }
    if "phone" in kept and _is_fax(kept["phone"], block):
        del kept["phone"]
    return SignatureFields(**kept)


def signature_line(
    from_name: str, from_addr: str, fields: SignatureFields | None, *, internal: bool
) -> str:
    """Dòng chữ ký: nội bộ chỉ tên; người ngoài `tên | công ty | địa chỉ | điện thoại`.

    Args:
        from_name: Tên hiển thị ở header.
        from_addr: Địa chỉ người gửi.
        fields: Trường đã rút, `None` nếu chưa có.
        internal: Người gửi là nhân viên Baylink.

    Returns:
        Chuỗi rỗng khi người ngoài chưa rút được công ty, địa chỉ hay điện thoại.

    """
    name = from_name.strip()
    if not name or "@" in name:
        name = (fields.name if fields and not internal else None) or _name_from(from_addr)
    if internal:
        return name
    if fields is None:
        return ""
    details = [fields.company, fields.address, fields.phone]
    if not any(details):
        return ""
    return " | ".join(" ".join(part.split()) for part in [name, *details] if part)


def _name_from(address: str) -> str:
    local = address.split("@", 1)[0]
    return " ".join(local.replace(".", " ").replace("_", " ").split()).title()


def _squash(text: str) -> str:
    return " ".join(text.split()).casefold()


def _is_fax(phone: str, block: str) -> bool:
    needle = _squash(phone)
    found: list[bool] = []
    for line in block.splitlines():
        prefix, sep, suffix = _squash(line).partition(needle)
        if not sep:
            continue
        labels = _PHONE_LABEL.findall(prefix)
        found.append(labels[-1] == "fax" if labels else suffix.lstrip(" (").startswith("fax"))
    return bool(found) and all(found)

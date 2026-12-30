"""Giới hạn thao tác của agent trên trang web (`quoting_spec.md` mục 6). Code thuần."""

import re

_BLOCKED = re.compile(
    r"book|schedul|order|\bpay|tender|dispatch|confirm|ship now|purchase|buy|checkout|submit "
    r"shipment|create shipment|select|review|save|delete|log ?out|sign ?out",
    re.IGNORECASE,
)
_ALLOWED = re.compile(
    r"quote|rate|rating|\bnext\b|\badd\b|choose services|clear|close|dismiss", re.IGNORECASE
)
_CHOICE_ROLES = {"option", "combobox", "listbox", "listitem", "select", "textbox", "input"}


def may_click(role: str, name: str, allowed_values: tuple[str, ...] = ()) -> bool:
    """Chỉ cho bấm nút hỏi giá, ô chọn, và lựa chọn khớp một giá trị cần điền.

    Chữ trong danh sách chặn (book, schedule, pay...) thắng mọi trường hợp.
    """
    if _BLOCKED.search(name):
        return False
    if role in {"checkbox", "radio", "password"}:
        return False
    if role in {"option", "listitem"}:
        return any(v.lower() in name.lower() for v in allowed_values if v)
    if role in _CHOICE_ROLES:
        return True
    return bool(_ALLOWED.search(name))


def seen_on_page(carrier: str, price: str, page_text: str) -> bool:
    """Giá và hãng agent trả về phải có trên trang (không tính phần agent thêm trong ngoặc)."""
    text = page_text.replace(",", "").lower()
    base = carrier.split(" (")[0].strip().lower()
    number = price.replace(",", "").lstrip("$")
    whole = number.partition(".")
    wanted = {number, f"{whole[0]}.{whole[2]:0<2}" if whole[2] else number}
    return base in text and any(
        re.search(rf"\$\s*{re.escape(value)}(?!\d)", text) for value in wanted
    )

"""Dựng input cho LLM phân loại từng email (`classification_spec_v3.md` mục 3).

Mỗi email thành một khối `<email ...>`: header có cấu trúc (người gửi/nhận kèm nhóm của từng địa chỉ
tra từ bảng), subject, thân thư mới và chữ ký một dòng. Không có thư cũ được trích dẫn và không có
nhóm do code tính cho cả email, để model không tin theo một nhãn có thể sai. Toàn bộ là hàm thuần.
"""

from collections.abc import Mapping
from datetime import UTC, datetime

from pydantic import BaseModel

from falcon.agent.cleaning.parts import split_parts
from falcon.agent.cleaning.signature import block_key, signature_line
from falcon.backend.shipments.models import EmailView, SignatureFields
from falcon.backend.shipments.parties import PartyDirectory, is_baylink

MAX_PREVIOUS = 3
"""Số khối `previous` tối đa trong một prompt (spec mục 4)."""

_EPOCH = datetime.min.replace(tzinfo=UTC)
_NO_NEW_CONTENT = "(không có nội dung mới)"
_UNKNOWN_GROUP = "unknown"
_INTERNAL_GROUP = "internal"


class EmailBlock(BaseModel):
    """Khối văn bản của một email, chưa gắn `role`."""

    n: int
    email_id: int
    text: str


def build_email_blocks(
    emails: list[EmailView],
    directory: PartyDirectory,
    internal_addresses: frozenset[str] = frozenset(),
    signatures: Mapping[str, SignatureFields] | None = None,
) -> dict[int, EmailBlock]:
    """Dựng khối cho mọi email của một shipment, khóa theo `email_id`.

    Cần cả shipment vì đuôi lặp (chữ ký, boilerplate) phát hiện theo từng người gửi trên toàn bộ
    email. Danh sách "Please advise: A) ..." của Baylink được giữ nguyên (không thu gọn mẫu).

    Args:
        emails: Mọi email của shipment, thứ tự tùy ý.
        directory: Bảng tra nhóm.
        internal_addresses: Địa chỉ riêng lẻ của nhân viên Baylink ngoài domain Baylink.
        signatures: Trường chữ ký đã rút, theo `block_key`.

    Returns:
        Khối từng email; `n` là số thứ tự theo `(sent_at, id)`, từ 1.

    """
    ordered = sorted(emails, key=lambda e: (e.sent_at or _EPOCH, e.id))
    blocks: dict[int, EmailBlock] = {}
    known = signatures or {}
    for number, (email, parts) in enumerate(zip(ordered, split_parts(ordered), strict=True), 1):
        body, line = parts.body, ""
        if parts.block:
            internal = _group_of(email.from_addr, directory, internal_addresses) == _INTERNAL_GROUP
            fields = known.get(block_key(email.from_addr, parts.block))
            line = signature_line(email.from_name, email.from_addr, fields, internal=internal)
            if not line:
                # Chưa rút được: giữ nguyên khối, thà thừa còn hơn mất.
                body = f"{body}\n\n{parts.block}".strip()
        text = _render(number, email, body or _NO_NEW_CONTENT, line, directory, internal_addresses)
        blocks[email.id] = EmailBlock(n=number, email_id=email.id, text=text)
    return blocks


def render_prompt(current: EmailBlock, previous: list[EmailBlock]) -> str:
    """Ghép khối `current` và các khối `previous` (gần nhất trước) thành một prompt.

    Args:
        current: Email cần phân loại.
        previous: Email lùi lại, gần nhất đứng đầu; tối đa `MAX_PREVIOUS`.

    Returns:
        Chuỗi gồm khối `current` rồi `previous-1`, `previous-2`, ...

    Raises:
        ValueError: `previous` quá `MAX_PREVIOUS` phần tử.

    """
    if len(previous) > MAX_PREVIOUS:
        raise ValueError(f"Chỉ được đưa tối đa {MAX_PREVIOUS} email lùi, nhận {len(previous)}")
    parts = [_with_role(current, "current")]
    parts += [_with_role(block, f"previous-{k}") for k, block in enumerate(previous, start=1)]
    return "\n\n".join(parts)


def _with_role(block: EmailBlock, role: str) -> str:
    opening = f'<email n="{block.n}" '
    # Dòng đầu của `text` luôn là thẻ mở do `_render` dựng; chèn `role` ngay sau `n`.
    return block.text.replace(opening, f'{opening}role="{role}" ', 1)


def _render(
    number: int,
    email: EmailView,
    body: str,
    signature: str,
    directory: PartyDirectory,
    internal_addresses: frozenset[str],
) -> str:
    def people(addrs: list[str], names: list[str]) -> str:
        return "; ".join(
            _describe(addr, names[i] if i < len(names) else "", directory, internal_addresses)
            for i, addr in enumerate(addrs)
        )

    lines = [
        f'<email n="{number}" sent="{_format_time(email.sent_at)}">',
        "From: " + people([email.from_addr], [email.from_name]),
        "To: " + people(email.to_addrs, email.to_names),
    ]
    if email.cc_addrs:
        lines.append("Cc: " + people(email.cc_addrs, email.cc_names))
    lines.append(f"Subject: {email.subject}")
    documents = [a.filename for a in email.attachments if not a.content_type.startswith("image/")]
    if documents:
        lines.append("Attachments: " + "; ".join(documents))
    lines += ["Body:", body]
    if signature:
        lines.append(f"-- {signature}")
    lines.append("</email>")
    return "\n".join(lines)


def _describe(
    address: str, name: str, directory: PartyDirectory, internal_addresses: frozenset[str]
) -> str:
    """`Tên <địa chỉ> [nhóm]`; không có tên thì `địa chỉ [nhóm]`."""
    group = _group_of(address, directory, internal_addresses)
    clean = name.strip()
    shown = f"{clean} <{address}>" if clean and clean != address else address
    return f"{shown} [{group}]"


def _group_of(address: str, directory: PartyDirectory, internal_addresses: frozenset[str]) -> str:
    if address.strip().lower() in internal_addresses or is_baylink(address, directory):
        return _INTERNAL_GROUP
    channel = directory.channel_of(address)
    return channel.value if channel else _UNKNOWN_GROUP


def _format_time(sent_at: datetime | None) -> str:
    if sent_at is None:
        return "unknown"
    return sent_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")

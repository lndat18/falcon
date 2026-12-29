"""Chia từng email thành phần viết mới, khối chữ ký và thư cũ được trích dẫn.

Dùng chung cho input phân nhóm, input trích xuất và bước rút chữ ký, để cùng một email luôn ra
cùng một khối (`cleaning_spec.md` mục 3).
"""

from typing import NamedTuple

from falcon.agent.cleaning.email_cleaner import (
    find_repeated_lines,
    split_reply,
    split_trailing_repeats,
    strip_disclaimers,
    strip_link_targets,
    strip_media_refs,
)
from falcon.agent.cleaning.signature import check_repeated_block, split_signature
from falcon.backend.shipments.models import EmailView


class EmailParts(NamedTuple):
    """Các phần của một email đã làm sạch."""

    new: str
    """Toàn bộ phần viết mới, còn cả chữ ký."""
    body: str
    block: str
    quoted: str


def split_parts(emails: list[EmailView]) -> list[EmailParts]:
    """Chia mọi email của một shipment, giữ thứ tự đầu vào.

    Email không có câu chào kết thì tìm chữ ký bằng dòng cuối lặp lại của cùng người gửi.

    Args:
        emails: Mọi email của shipment (cần cả shipment để tìm dòng lặp).

    Returns:
        Một `EmailParts` cho mỗi email.

    """
    splits = [
        split_reply(strip_link_targets(strip_media_refs(email.body_text))) for email in emails
    ]
    news = [strip_disclaimers(new) for new, _ in splits]
    by_sender: dict[str, list[str]] = {}
    for email, new in zip(emails, news, strict=True):
        by_sender.setdefault(email.from_addr.strip().lower(), []).append(new)
    repeated = {sender: find_repeated_lines(bodies) for sender, bodies in by_sender.items()}

    parts: list[EmailParts] = []
    for email, new, (_, quoted) in zip(emails, news, splits, strict=True):
        body, block = split_signature(new)
        if not block:
            sender = email.from_addr.strip().lower()
            body, block = check_repeated_block(*split_trailing_repeats(new, repeated[sender]))
        parts.append(EmailParts(new, body, block, quoted))
    return parts

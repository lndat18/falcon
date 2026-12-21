"""Đọc header `In-Reply-To` / `References` để ghép thread (hàm thuần, không I/O)."""

import re
from email.message import Message

_MESSAGE_ID_RE = re.compile(r"<[^<>\s]+>")


def extract_message_ids(raw: str) -> list[str]:
    """Lấy các token `<...>` trong giá trị header.

    Args:
        raw: Giá trị header, có thể nhiều dòng hoặc lẫn ký tự rác giữa các token.

    Returns:
        Message-id theo thứ tự xuất hiện, bỏ trùng (giữ lần đầu), giữ nguyên dấu `<>`.

    """
    return list(dict.fromkeys(_MESSAGE_ID_RE.findall(raw.replace("\x00", ""))))


def _header_ids(message: Message, name: str) -> list[str]:
    try:
        return extract_message_ids(" ".join(str(value) for value in message.get_all(name, [])))
    except Exception:  # noqa: BLE001 - header hỏng không được làm hỏng cả mail
        return []


def parse_thread_headers(message: Message) -> tuple[str, list[str]]:
    """Đọc header ghép thread của một thư.

    Args:
        message: Thư đã parse bằng `email`.

    Returns:
        `(in_reply_to, reference_ids)`; `in_reply_to` là token đầu tiên của `In-Reply-To`
        (rỗng nếu không có), `reference_ids` rỗng nếu không có `References`.

    """
    in_reply_to = _header_ids(message, "In-Reply-To")
    return (in_reply_to[0] if in_reply_to else "", _header_ids(message, "References"))

"""Định dạng giá trị hiển thị trên web (hàm thuần, dùng làm Jinja filter)."""

import re
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from html import escape, unescape
from typing import Literal, NamedTuple, Protocol
from urllib.parse import unquote

from falcon.backend.shipments.models import (
    INLINE_IMAGE_TYPES,
    AttachmentInfo,
    SyncStatus,
)

_SIZE_UNITS = ("KB", "MB", "GB")

# Đặt trước HTML của mail: từ xa chỉ tải được ảnh `https` (như Foxmail, chấp nhận pixel theo dõi),
# mọi thứ khác bị chặn; ảnh và link không gửi referrer.
_MAIL_HEAD = (
    '<!doctype html><meta charset="utf-8">'
    '<meta http-equiv="Content-Security-Policy" '
    """content="default-src 'none'; style-src 'unsafe-inline'; img-src data: https: {images}">"""
    '<meta name="referrer" content="no-referrer">'
    '<base target="_blank">'
    "<style>:root{{color-scheme:light}}"
    "body{{margin:12px;background:#fff;color:#000;font-family:system-ui,sans-serif}}</style>"
)
# Phải khớp `--mail-gray`/`--mail-blue` (chế độ sáng) trong base.html; mail luôn nền trắng.
MailTone = Literal["gray", "blue"]
_TONE_COLORS: dict[MailTone, str] = {"gray": "#eef2f2", "blue": "#dcebff"}
# Dấu hiệu trong thuộc tính style của khối header trích dẫn (From/Date/To/Subject):
# Foxmail tô nền #efefef, Outlook kẻ viền trên; webmail có thể ghi lại màu dạng rgb().
_QUOTED_HEADER_SELECTORS = ",".join(
    [
        f'[style*="{prop}:{space}{color}" i]'
        for prop in ("background", "background-color")
        for space in ("", " ")
        for color in ("#efefef", "rgb(239, 239, 239)")
    ]
    + [
        f'div[style*="border-top:{space}solid {color}" i]'
        for space in ("", " ")
        for color in ("#e1e1e1", "#b5c4df")
    ]
    + [f'div[style*="border-color: rgb({rgb})" i]' for rgb in ("225, 225, 225", "181, 196, 223")]
)
# `src="cid:..."`, `background="cid:..."` và `url(cid:...)` trong HTML mail.
_CID_REFERENCE_RE = re.compile(
    r"""(?P<prefix>(?:\b(?:src|background)\s*=|url\()\s*["']?)cid:(?P<cid>[^"'\s>)]+)""",
    re.IGNORECASE,
)
# HTML mail có thể tự bật lại referrer (lộ URL chứa mã shipment cho server ảnh) bằng thẻ meta
# hoặc thuộc tính `referrerpolicy`. Tên thẻ, tên thuộc tính không mã hóa entity được: đổi tên là đủ.
_REFERRER_OVERRIDE_RE = re.compile(r"<(?=meta\b)|\b(?=referrerpolicy\s*=)", re.IGNORECASE)


def _disable_referrer_override(match: re.Match[str]) -> str:
    return "<x-" if match[0] == "<" else "data-"


def email_document(
    body_html: str,
    attachments: Sequence[AttachmentInfo],
    image_base_url: str,
    tone: MailTone,
) -> str:
    """Bọc HTML của mail thành tài liệu cho `iframe srcdoc`.

    HTML không được lọc: an toàn nhờ iframe `sandbox` không có `allow-scripts`
    và CSP chèn ở đầu tài liệu. Ảnh chỉ được tải từ `data:`, `https:` và
    `image_base_url`. Thẻ `meta` và `referrerpolicy` của mail bị vô hiệu.

    Args:
        body_html: HTML gốc của mail (không tin cậy).
        attachments: File đính kèm của mail, dùng để đổi `cid:` thành URL.
        image_base_url: URL tuyệt đối của route ảnh nhúng, kết thúc bằng `/`.
        tone: Màu header của mail; áp cho cả header trích dẫn trong thân thư.

    Returns:
        Tài liệu HTML; template phải escape khi đưa vào thuộc tính.

    """
    urls = {a.content_id: f"{image_base_url}{a.id}" for a in attachments if a.content_id}

    def to_url(match: re.Match[str]) -> str:
        url = urls.get(unquote(unescape(match["cid"])))
        return match[0] if url is None else match["prefix"] + url

    head = _MAIL_HEAD.format(images=escape(image_base_url))
    quoted = (
        f"<style>{_QUOTED_HEADER_SELECTORS}{{background:{_TONE_COLORS[tone]}!important}}</style>"
    )
    body = _REFERRER_OVERRIDE_RE.sub(_disable_referrer_override, body_html)
    return head + quoted + _CID_REFERENCE_RE.sub(to_url, body)


def file_attachments(body_html: str, attachments: Sequence[AttachmentInfo]) -> list[AttachmentInfo]:
    """Lọc ra file đính kèm thật, bỏ ảnh nhúng đã hiện trong thân mail.

    Args:
        body_html: HTML gốc của mail.
        attachments: Mọi file đính kèm của mail.

    Returns:
        File cần liệt kê, giữ nguyên thứ tự.

    """
    shown = {unquote(unescape(m["cid"])) for m in _CID_REFERENCE_RE.finditer(body_html)}
    return [
        a
        for a in attachments
        if not (a.content_id in shown and a.content_type.lower() in INLINE_IMAGE_TYPES)
    ]


def file_extension(filename: str) -> str:
    """Đuôi file viết thường, không có dấu chấm; rỗng nếu không có."""
    _, dot, extension = filename.rpartition(".")
    return extension.lower() if dot and extension.isalnum() else ""


def format_datetime(value: datetime | None) -> str:
    """Ngày giờ theo múi giờ của máy chạy web, kiểu Việt Nam `dd/mm/yyyy HH:MM`.

    Args:
        value: Thời điểm có múi giờ, hoặc `None` nếu mail thiếu header Date.

    Returns:
        Chuỗi ngày giờ, hoặc `—`.

    """
    return value.astimezone().strftime("%d/%m/%Y %H:%M") if value else "—"


def format_full_datetime(value: datetime | None) -> str:
    """Ngày giờ đầy đủ kiểu Foxmail: `Monday, 30 November 2026 (Mon) 23:59`.

    Args:
        value: Thời điểm có múi giờ, hoặc `None` nếu mail thiếu header Date.

    Returns:
        Chuỗi theo múi giờ của máy chạy web, hoặc `—`.

    """
    return value.astimezone().strftime("%A, %d %B %Y (%a) %H:%M") if value else "—"


def display_name(name: str, address: str) -> str:
    """Tên hiển thị của một liên hệ; thiếu tên thì dùng phần trước `@`.

    Args:
        name: Tên trong header, có thể rỗng.
        address: Địa chỉ email.

    Returns:
        Tên để hiển thị.

    """
    return name or address.partition("@")[0]


def contacts(addresses: Sequence[str], names: Sequence[str]) -> list[tuple[str, str]]:
    """Ghép địa chỉ với tên hiển thị theo thứ tự.

    Args:
        addresses: Danh sách địa chỉ.
        names: Tên cùng thứ tự; rỗng với mail lưu trước migration 004.

    Returns:
        Các cặp (tên hiển thị, địa chỉ), đủ mọi địa chỉ.

    """
    padded = [*names, *[""] * len(addresses)]
    return [(display_name(n, a), a) for a, n in zip(addresses, padded, strict=False)]


def format_size(size_bytes: int) -> str:
    """Dung lượng dễ đọc (B, KB, MB, GB; cơ số 1024).

    Args:
        size_bytes: Số byte, không âm.

    Returns:
        Chuỗi kèm đơn vị.

    """
    if size_bytes < 1024:
        return f"{size_bytes} B"
    size = float(size_bytes)
    for unit in _SIZE_UNITS:
        size /= 1024
        if size < 1024 or unit == _SIZE_UNITS[-1]:
            break
    return f"{size:.1f} {unit}"


class SyncBadge(NamedTuple):
    """Dòng trạng thái sync trên header: chữ, có cần cảnh báo không, chi tiết khi rê chuột."""

    text: str
    stale: bool
    detail: str


def stale_after(interval_seconds: int) -> timedelta:
    """Quá thời gian này không có lượt sync thành công thì coi là worker có vấn đề."""
    return timedelta(seconds=max(3 * interval_seconds, 15 * 60))


def describe_sync(status: SyncStatus | None, now: datetime, limit: timedelta) -> SyncBadge:
    """Mô tả trạng thái sync cho header.

    Args:
        status: Kết quả lượt sync gần nhất, `None` nếu worker chưa chạy.
        now: Thời điểm hiện tại (có múi giờ).
        limit: Ngưỡng coi là quá lâu không sync được (xem `stale_after`).

    Returns:
        Chữ hiển thị, cờ cảnh báo, chi tiết lỗi gần nhất.

    """
    if status is None or status.last_success_at is None:
        return SyncBadge("Not synced yet", True, "The sync worker has not finished a round")
    age = now - status.last_success_at
    detail = f"Last error: {status.last_error}" if status.last_error else ""
    return SyncBadge(f"Synced {_ago(age)}", age > limit or bool(status.last_error), detail)


def _ago(age: timedelta) -> str:
    minutes = int(age.total_seconds() // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    if minutes < 48 * 60:
        return f"{minutes // 60} h ago"
    return f"{minutes // (24 * 60)} days ago"


class Dated(Protocol):
    """Đối tượng có thời điểm gửi."""

    @property
    def sent_at(self) -> datetime | None:
        """Thời điểm gửi, `None` nếu thư thiếu ngày."""
        ...


class DayGroup[T: Dated](NamedTuple):
    """Các email cùng một ngày (giờ local của máy chạy web)."""

    label: str
    emails: list[T]


def _local_date(value: datetime | None) -> date | None:
    return value.astimezone().date() if value else None


def _day_label(day: date | None, today: date) -> str:
    if day is None:
        return "No date"
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    return day.strftime("%d/%m/%Y")


def group_emails_by_day[T: Dated](emails: Sequence[T], today: date) -> list[DayGroup[T]]:
    """Nhóm email liên tiếp theo ngày gửi, giữ nguyên thứ tự đầu vào.

    Args:
        emails: Email đã sắp mới nhất trước.
        today: Ngày hiện tại (local) để đặt nhãn Today/Yesterday.

    Returns:
        Danh sách nhóm; nhãn dạng `Today (3 messages)` (số ít: `1 message`).
        Mail thiếu ngày vào nhóm `No date`.

    """
    days: list[tuple[date | None, list[T]]] = []
    for email in emails:
        day = _local_date(email.sent_at)
        if days and days[-1][0] == day:
            days[-1][1].append(email)
        else:
            days.append((day, [email]))
    return [
        DayGroup(
            f"{_day_label(day, today)} ({len(group)} message{'' if len(group) == 1 else 's'})",
            group,
        )
        for day, group in days
    ]


def format_row_time(value: datetime | None, today: date) -> str:
    """Giờ `HH:MM` nếu gửi hôm nay hoặc hôm qua, còn lại là ngày `dd/mm/yyyy`."""
    day = _local_date(value)
    if day is None:
        return "—"
    if day in (today, today - timedelta(days=1)):
        return value.astimezone().strftime("%H:%M") if value else "—"
    return day.strftime("%d/%m/%Y")

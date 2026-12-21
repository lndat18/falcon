"""Dựng dữ liệu tab nhóm ở trang chi tiết shipment, để kiểm tra phân nhóm email bằng mắt.

Mỗi email được gán nhóm riêng bằng `group_email` (From/To/Cc); tab chỉ lọc danh sách email
theo nhóm đó, xếp theo ngày như tab All.
"""

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from falcon.backend.shipments import EmailView, PartyDirectory, group_email
from falcon.backend.shipments.parties import EmailGroup

UNKNOWN = "unknown"
CONFLICT = "conflict"
_EPOCH = datetime.min.replace(tzinfo=UTC)
GROUP_TABS = (
    ("shipper", "Shipper"),
    ("agency", "Agency"),
    ("airline", "Airline"),
    ("warehouse", "Warehouse"),
    ("trucker", "Trucker"),
    ("internal", "Internal"),
)
"""Tab luôn hiện (nút mờ khi không có email)."""
OPTIONAL_TABS = ((UNKNOWN, "Unknown"), (CONFLICT, "Conflict"))
"""Tab chỉ hiện khi có email."""


class ChannelTab(BaseModel):
    """Một tab nhóm: các email của nhóm đó, mới nhất trước."""

    key: str
    label: str
    emails: list[EmailView] = Field(default_factory=list)

    @property
    def email_count(self) -> int:
        """Số email trong tab."""
        return len(self.emails)


class ChannelView(BaseModel):
    """Kết quả phân nhóm của cả shipment."""

    tabs: list[ChannelTab]
    channel_by_email: dict[int, str]


def group_key(group: EmailGroup) -> str:
    """Khóa hiển thị của nhóm: tên nhóm, hoặc `unknown`/`conflict` khi chưa xác định."""
    return group.group.value if group.group else group.status.value


def build_channel_view(emails: list[EmailView], directory: PartyDirectory) -> ChannelView:
    """Gán nhóm từng email và gom theo tab.

    Args:
        emails: Mọi email của shipment.
        directory: Bảng tra nhóm.

    Returns:
        Tab cho 6 nhóm (luôn có) cùng `unknown`/`conflict` (chỉ khi có email), và nhóm của
        từng email. Email trong tab xếp mới → cũ.

    """
    by_key: dict[str, list[EmailView]] = {key: [] for key, _ in (*GROUP_TABS, *OPTIONAL_TABS)}
    channel_by_email: dict[int, str] = {}
    for email in sorted(emails, key=_email_key, reverse=True):
        key = group_key(group_email(email, directory))
        by_key[key].append(email)
        channel_by_email[email.id] = key
    tabs = [ChannelTab(key=key, label=label, emails=by_key[key]) for key, label in GROUP_TABS]
    tabs += [
        ChannelTab(key=key, label=label, emails=by_key[key])
        for key, label in OPTIONAL_TABS
        if by_key[key]
    ]
    return ChannelView(tabs=tabs, channel_by_email=channel_by_email)


def _email_key(email: EmailView) -> tuple[datetime, int]:
    return (email.sent_at or _EPOCH, email.id)

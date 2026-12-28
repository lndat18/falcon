"""Dựng dữ liệu tab nhóm ở trang chi tiết shipment, để kiểm tra phân nhóm email bằng mắt.

Mỗi email được gán nhóm riêng bằng `group_email` (From/To/Cc). Code bỏ trống thì dùng nhóm AI đã lưu
khi AI chắc, còn lại chỉ kèm gợi ý (`agent/classification/ai_groups_spec.md`). Tab chỉ lọc danh
sách email theo nhóm đó, xếp theo ngày như tab All.
"""

from collections.abc import Mapping
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from falcon.backend.shipments import EmailView, PartyDirectory, group_email
from falcon.backend.shipments.ai_groups import AiGroup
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
    unknown_by_email: dict[int, list[str]] = Field(
        default_factory=dict, description="Địa chỉ lạ của từng email (chỉ email có địa chỉ lạ)."
    )
    ai_by_email: dict[int, AiGroup] = Field(
        default_factory=dict,
        description="Kết quả AI của email code bỏ trống: nhóm đang hiện (`applied`) hoặc gợi ý.",
    )

    @property
    def ai_applied_ids(self) -> set[int]:
        """Email đang hiện nhóm do AI gán."""
        return {email_id for email_id, ai in self.ai_by_email.items() if ai.applied}


def group_key(group: EmailGroup) -> str:
    """Khóa hiển thị của nhóm: tên nhóm, hoặc `unknown`/`conflict` khi chưa xác định."""
    return group.group.value if group.group else group.status.value


def build_channel_view(
    emails: list[EmailView], directory: PartyDirectory, ai: Mapping[int, AiGroup] | None = None
) -> ChannelView:
    """Gán nhóm từng email và gom theo tab.

    Args:
        emails: Mọi email của shipment.
        directory: Bảng tra nhóm.
        ai: Kết quả AI đã lưu theo `email_id`; bị bỏ qua ở email code đã gán được.

    Returns:
        Tab cho 6 nhóm (luôn có) cùng `unknown`/`conflict` (chỉ khi có email), và nhóm của
        từng email, địa chỉ lạ của từng email. Email trong tab xếp mới → cũ.

    """
    by_key: dict[str, list[EmailView]] = {key: [] for key, _ in (*GROUP_TABS, *OPTIONAL_TABS)}
    channel_by_email: dict[int, str] = {}
    unknown_by_email: dict[int, list[str]] = {}
    ai_by_email: dict[int, AiGroup] = {}
    for email in sorted(emails, key=_email_key, reverse=True):
        group = group_email(email, directory)
        key = group_key(group)
        suggestion = (ai or {}).get(email.id)
        if group.group is None and suggestion is not None and suggestion.status != "error":
            ai_by_email[email.id] = suggestion
            if suggestion.applied and suggestion.party is not None:
                key = suggestion.party.value
        by_key[key].append(email)
        channel_by_email[email.id] = key
        if group.unknown_addresses:
            unknown_by_email[email.id] = group.unknown_addresses
    tabs = [ChannelTab(key=key, label=label, emails=by_key[key]) for key, label in GROUP_TABS]
    tabs += [
        ChannelTab(key=key, label=label, emails=by_key[key])
        for key, label in OPTIONAL_TABS
        if by_key[key]
    ]
    return ChannelView(
        tabs=tabs,
        channel_by_email=channel_by_email,
        unknown_by_email=unknown_by_email,
        ai_by_email=ai_by_email,
    )


def _email_key(email: EmailView) -> tuple[datetime, int]:
    return (email.sent_at or _EPOCH, email.id)

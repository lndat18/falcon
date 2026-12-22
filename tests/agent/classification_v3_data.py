"""Dữ liệu giả dùng chung cho test classification v3 (tên, domain, nội dung đều bịa)."""

from datetime import UTC, datetime

from falcon.backend.shipments.models import AttachmentInfo, EmailView
from falcon.backend.shipments.parties import Channel, PartyDirectory

DIRECTORY = PartyDirectory(
    domains={
        "shipper.example": Channel.SHIPPER,
        "agency.example": Channel.AGENCY,
        "airline.example": Channel.AIRLINE,
    }
)
OPS = "ops@baylinkusa.com"
MARIA = "maria@shipper.example"
KEN = "ken@agency.example"
STRANGER = "pat@nowhere.example"


def at(day: int, hour: int = 9) -> datetime:
    return datetime(2026, 11, day, hour, 0, tzinfo=UTC)


def mail(
    email_id: int,
    *,
    sender: str = OPS,
    to: list[str] | None = None,
    cc: list[str] | None = None,
    subject: str = "AE-100 pickup",
    body: str | None = None,
    sent_at: datetime | None = None,
    from_name: str = "",
    to_names: list[str] | None = None,
    cc_names: list[str] | None = None,
    in_reply_to: str | None = None,
    refs: list[str] | None = None,
    message_id: str | None = None,
    attachments: list[str] | None = None,
) -> EmailView:
    return EmailView(
        id=email_id,
        subject=subject,
        from_addr=sender,
        from_name=from_name,
        to_addrs=[MARIA] if to is None else to,
        to_names=to_names or [],
        cc_addrs=cc or [],
        cc_names=cc_names or [],
        sent_at=sent_at or at(1, email_id),
        body_text=f"Unique body line {email_id}" if body is None else body,
        attachments=[
            AttachmentInfo(id=i, filename=name, content_type="application/pdf", size_bytes=10)
            for i, name in enumerate(attachments or [], start=1)
        ],
        message_id=f"<m{email_id}@x>" if message_id is None else message_id,
        in_reply_to=in_reply_to,
        reference_ids=refs,
    )

"""Model dữ liệu đọc từ DB: danh sách shipment, email và file đính kèm."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class ShipmentSummary(BaseModel):
    """Một hàng ở trang danh sách shipment."""

    code: str
    email_count: int
    attachment_count: int
    first_sent_at: datetime | None
    latest_sent_at: datetime | None
    latest_subject: str
    latest_from: str


class AttachmentInfo(BaseModel):
    """Metadata file đính kèm hiển thị trên web."""

    id: int
    filename: str
    content_type: str
    size_bytes: int


class StoredAttachment(BaseModel):
    """Bản ghi attachment dùng để phục vụ tải file."""

    filename: str
    sha256: str


class EmailView(BaseModel):
    """Một email trong trang chi tiết shipment."""

    model_config = ConfigDict(frozen=True)

    id: int
    subject: str
    from_addr: str
    to_addrs: list[str]
    cc_addrs: list[str]
    sent_at: datetime | None
    body_text: str
    attachments: list[AttachmentInfo]


class ShipmentDetail(BaseModel):
    """Shipment kèm toàn bộ email của nó."""

    code: str
    emails: list[EmailView]

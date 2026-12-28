"""Model dữ liệu đọc từ DB: danh sách shipment, email và file đính kèm."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

# Loại ảnh web hiển thị được ngay trong thân mail. Không có SVG vì SVG chạy được script.
INLINE_IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/bmp", "image/webp"})

# Mail nằm trong các folder này là mail mình gửi đi, không bao giờ tính là "chưa đọc".
SENT_FOLDERS = frozenset({"Sent Items"})


class ShipmentSummary(BaseModel):
    """Một hàng ở trang danh sách shipment."""

    code: str
    email_count: int
    attachment_count: int
    first_sent_at: datetime | None
    latest_sent_at: datetime | None
    latest_subject: str
    latest_from: str
    unread_count: int = 0


class AttachmentInfo(BaseModel):
    """Metadata file đính kèm hiển thị trên web."""

    id: int
    filename: str
    content_type: str
    size_bytes: int
    content_id: str = ""


class StoredAttachment(BaseModel):
    """Bản ghi attachment dùng để phục vụ tải file."""

    filename: str
    sha256: str
    content_type: str = ""


class EmailView(BaseModel):
    """Một email trong trang chi tiết shipment."""

    model_config = ConfigDict(frozen=True)

    id: int
    subject: str
    from_addr: str
    to_addrs: list[str]
    cc_addrs: list[str]
    from_name: str = ""
    to_names: list[str] = Field(default_factory=list)
    cc_names: list[str] = Field(default_factory=list)
    sent_at: datetime | None
    body_text: str
    body_html: str = ""
    attachments: list[AttachmentInfo]
    is_read: bool = True
    message_id: str = ""
    in_reply_to: str | None = None  # None = chưa backfill
    reference_ids: list[str] | None = None


class SignatureFields(BaseModel):
    """Các trường rút từ một khối chữ ký (`cleaning_spec.md` mục 5)."""

    name: str | None = None
    company: str | None = None
    address: str | None = None
    phone: str | None = None


class WeekStats(BaseModel):
    """Số liệu của một khoảng thời gian (thường là một tuần)."""

    new_shipments: int
    active_shipments: int
    emails: int
    unassigned: int


class SyncStatus(BaseModel):
    """Kết quả lượt sync gần nhất do worker ghi lại."""

    last_attempt_at: datetime
    last_success_at: datetime | None
    last_error: str


class ShipmentDetail(BaseModel):
    """Shipment kèm toàn bộ email của nó."""

    code: str
    emails: list[EmailView]


class UnassignedSummary(BaseModel):
    """Một hàng ở trang mail chưa có mã shipment."""

    id: int
    subject: str
    from_addr: str
    from_name: str = ""
    sent_at: datetime | None
    folders: list[str]
    attachment_count: int
    is_read: bool


class UnassignedList(BaseModel):
    """Danh sách mail rời đã cắt theo `limit`.

    Attributes:
        items: Mail mới nhất trước, tối đa `limit`.
        total: Tổng số mail rời khớp bộ lọc (không bị cắt).
        unread_total: Số mail rời chưa đọc, không phụ thuộc bộ lọc.

    """

    items: list[UnassignedSummary]
    total: int
    unread_total: int

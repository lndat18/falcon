"""Model dữ liệu của bước ingestion (trạng thái IMAP và email đã parse)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ParsedAttachment(BaseModel):
    """File đính kèm đã tách khỏi email."""

    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    content: bytes = Field(repr=False)
    content_id: str = ""  # bỏ dấu <>; rỗng nếu không có


class ParsedEmail(BaseModel):
    """Email đã chuẩn hóa, sẵn sàng ghi DB."""

    message_id: str
    subject: str
    from_addr: str
    to_addrs: list[str]
    cc_addrs: list[str]
    from_name: str = ""
    to_names: list[str] = Field(default_factory=list)  # cùng thứ tự với to_addrs
    cc_names: list[str] = Field(default_factory=list)
    sent_at: datetime | None
    body_text: str = Field(repr=False)
    body_html: str = Field(default="", repr=False)  # chưa lọc, không tin cậy
    in_reply_to: str = ""
    reference_ids: list[str] = Field(default_factory=list)
    attachments: list[ParsedAttachment]


class FolderSyncState(BaseModel):
    """Con trỏ đồng bộ đã lưu của một folder."""

    uidvalidity: int
    last_uid: int
    all_mail: bool = True  # False: con trỏ cũ chỉ quét mail có mã, không dùng để resume


class FolderStatus(BaseModel):
    """Trạng thái UID của một folder IMAP ngay sau khi SELECT.

    Attributes:
        uidvalidity: UIDVALIDITY; đổi giá trị nghĩa là mọi UID cũ mất hiệu lực.
        uidnext: UID sẽ cấp cho mail kế tiếp trong folder.

    """

    model_config = ConfigDict(frozen=True)

    uidvalidity: int
    uidnext: int

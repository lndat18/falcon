"""Trạng thái agent mang theo giữa các lần chạy của một shipment.

Agent không đọc lại toàn bộ luồng email. Mỗi lần chạy nó nhận trạng thái này cộng với các email
mới (id lớn hơn `last_email_id`), cập nhật `extracted` và tóm tắt từng kênh, rồi lưu lại.
Thông tin cũ vì thế nằm ở dạng có cấu trúc (kèm nguồn) thay vì văn xuôi dễ sai lệch.
"""

from datetime import datetime

from pydantic import BaseModel, Field

from falcon.agent.extraction.models import ExtractedShipment
from falcon.backend.shipments.parties import Channel


class ChannelSummary(BaseModel):
    """Tóm tắt ngắn cuộc trao đổi với một kênh (shipper, agency, airline, internal)."""

    channel: Channel
    summary: str = Field(default="", description="Tình hình hiện tại, vài câu.")
    open_questions: list[str] = Field(
        default_factory=list, description="Điều ta đã hỏi mà bên kia chưa trả lời."
    )
    last_email_id: int | None = None


class ShipmentState(BaseModel):
    """Bộ nhớ của agent cho một mã shipment."""

    code: str
    extracted: ExtractedShipment = Field(default_factory=ExtractedShipment)
    channels: dict[Channel, ChannelSummary] = Field(default_factory=dict)
    last_email_id: int = Field(
        default=0, description="Email có id lớn nhất đã được xử lý; chỉ đưa email id lớn hơn."
    )
    updated_at: datetime | None = None

    def pending(self, email_ids: list[int]) -> list[int]:
        """Lọc ra các id email chưa được xử lý, giữ thứ tự tăng dần.

        Args:
            email_ids: Id của mọi email hiện có trong shipment.

        Returns:
            Các id lớn hơn `last_email_id`.

        """
        return sorted(i for i in email_ids if i > self.last_email_id)

    def summary_for(self, channel: Channel) -> ChannelSummary:
        """Lấy tóm tắt của một kênh, tạo bản rỗng nếu kênh chưa có.

        Args:
            channel: Kênh cần tóm tắt.

        Returns:
            Tóm tắt đã lưu hoặc một bản rỗng mới.

        """
        return self.channels.get(channel) or ChannelSummary(channel=channel)

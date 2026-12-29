"""Schema kết quả trích xuất thông tin lô hàng từ email và chứng từ.

Agent trả về `ExtractedShipment`. Mỗi giá trị kèm `Source` (email nào, câu nào) để người dùng
kiểm chứng trước khi dùng số liệu đi lấy giá. Chỗ thiếu hoặc mâu thuẫn thì ghi vào
`missing` / `conflicts` chứ không đoán (xem CLAUDE.md).

Tên `LoadDetail` (không phải `ShipmentDetail`) để khỏi trùng với `falcon.backend.shipments`.
"""

from typing import Literal

from pydantic import BaseModel, Field

from falcon.backend.shipments.pickup import LB_PER_KG


class Source(BaseModel):
    """Nơi một thông tin được lấy ra, dùng để đối chiếu."""

    email_id: int
    filename: str | None = Field(
        default=None, description="Tên file đính kèm nếu thông tin nằm trong chứng từ."
    )
    quote: str = Field(description="Câu nguyên văn trong email hoặc chứng từ.")


class Party(BaseModel):
    """Một bên tham gia lô hàng (agent, shipper, consignee, nơi pickup)."""

    company: str
    address: str | None = None
    zip_code: str | None = None
    contact_name: str | None = None
    phone: str | None = None
    email: str | None = None
    sources: list[Source] = Field(default_factory=list)


class Package(BaseModel):
    """Một nhóm kiện hàng cùng quy cách (ví dụ 2 pallet 48x40x64)."""

    quantity: int = Field(gt=0)
    packaging: str | None = Field(default=None, description="pallet, crate, carton...")
    weight: float | None = Field(default=None, gt=0, description="Cân nặng MỖI kiện.")
    weight_unit: Literal["lb", "kg"] = "lb"
    length: float | None = Field(default=None, gt=0)
    width: float | None = Field(default=None, gt=0)
    height: float | None = Field(default=None, gt=0)
    dimension_unit: Literal["in", "cm"] = "in"

    @property
    def weight_lb(self) -> float | None:
        """Cân nặng mỗi kiện quy ra pound; `None` nếu chưa biết."""
        if self.weight is None:
            return None
        return self.weight * LB_PER_KG if self.weight_unit == "kg" else self.weight


class LoadDetail(BaseModel):
    """Thông tin hàng hóa, lấy từ email của shipper đối chiếu với chứng từ."""

    commodity: str | None = None
    packages: list[Package] = Field(default_factory=list)
    is_hazmat: bool | None = Field(
        default=None, description="None nếu chưa ai xác nhận; không tự suy ra."
    )
    pickup_reference: str | None = None
    dock_hours: str | None = None
    sources: list[Source] = Field(default_factory=list)

    @property
    def total_weight_lb(self) -> float | None:
        """Tổng cân nặng (pound); `None` nếu có nhóm kiện chưa biết cân nặng.

        Tính bằng code, không để LLM cộng, để con số dùng đi lấy giá không sai số học.
        """
        weights = [(p.quantity, p.weight_lb) for p in self.packages]
        if not weights or any(w is None for _, w in weights):
            return None
        return sum(q * w for q, w in weights if w is not None)


class ExtractedShipment(BaseModel):
    """Kết quả trích xuất cho một mã shipment."""

    agent: Party | None = Field(default=None, description="Agent phía nước nhận hàng.")
    shipper: Party | None = None
    pickup_location: Party | None = Field(
        default=None, description="Nơi trucker đến lấy hàng, có thể khác shipper (kho thuê)."
    )
    consignee_house: Party | None = Field(
        default=None, description="Consignee trên HAWB / chứng từ của shipper."
    )
    consignee_master: Party | None = Field(
        default=None, description="Consignee trên MAWB nếu agent chỉ định khác."
    )
    detail: LoadDetail | None = None
    conflicts: list[str] = Field(
        default_factory=list, description="Các điểm email và chứng từ nói khác nhau."
    )
    missing: list[str] = Field(
        default_factory=list, description="Trường bắt buộc chưa có trong email/chứng từ."
    )

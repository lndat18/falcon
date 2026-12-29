"""Thông tin pickup đã trích xuất: kiểu, phép tính, đọc và ghi (`pickup_extraction_spec.md`).

Package `agent` gọi model và ghi kết quả; module này không gọi model.
"""

from collections.abc import Collection
from datetime import datetime
from typing import Literal

from psycopg import Connection
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

LB_PER_KG = 2.20462

TEXT_FIELDS = (
    "total_weight",
    "company",
    "street",
    "city",
    "state",
    "zip_code",
    "contact_name",
    "phone",
    "email",
    "ready_date",
    "pickup_hours",
    "reference",
    "commodity",
    "hazmat",
    "stackable",
    "transport_note",
)
_ADDRESS_REQUIRED = ("street", "city", "state", "zip_code")
_DIMENSIONS = ("length", "width", "height")


class Sourced(BaseModel):
    """Một giá trị kèm nơi lấy ra nó."""

    value: str
    email_id: int | None = None
    filename: str | None = None
    quote: str = ""
    verified: bool = False


class PackageLine(BaseModel):
    """Một nhóm kiện cùng quy cách."""

    quantity: Sourced | None = None
    packaging: Sourced | None = None
    length: Sourced | None = None
    width: Sourced | None = None
    height: Sourced | None = None
    dimension_unit: Literal["in", "cm"] | None = None
    weight_each: Sourced | None = None
    weight_unit: Literal["lb", "kg"] | None = None


class PickupInfo(BaseModel):
    """Thông tin để book trucker của một shipment; chỗ chưa biết để trống."""

    packages: list[PackageLine] = Field(default_factory=list)
    total_weight_unit: Literal["lb", "kg"] | None = None
    total_weight: Sourced | None = None
    company: Sourced | None = None
    street: Sourced | None = None
    city: Sourced | None = None
    state: Sourced | None = None
    zip_code: Sourced | None = None
    contact_name: Sourced | None = None
    phone: Sourced | None = None
    email: Sourced | None = None
    ready_date: Sourced | None = None
    pickup_hours: Sourced | None = None
    reference: Sourced | None = None
    commodity: Sourced | None = None
    hazmat: Sourced | None = None
    stackable: Sourced | None = None
    transport_note: Sourced | None = None
    conflicts: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    skipped_files: list[str] = Field(default_factory=list)


def parse_number(value: str) -> float | None:
    """Số không âm, cho phép dấu phẩy hàng nghìn; `None` nếu không phải số."""
    text = value.strip().replace(",", "")
    whole, _, fraction = text.partition(".")
    if not whole.isdecimal() or (fraction and not fraction.isdecimal()):
        return None
    return float(text)


def missing_required(info: PickupInfo) -> list[str]:
    """Tên các trường bắt buộc để book còn thiếu (spec mục 5.1)."""
    lines = info.packages
    missing: list[str] = []
    if not lines or any(line.quantity is None for line in lines):
        missing.append("packages")
    if not lines or any(getattr(line, name) is None for line in lines for name in _DIMENSIONS):
        missing.append("dimensions")
    if info.total_weight is None and (not lines or any(x.weight_each is None for x in lines)):
        missing.append("weight")
    missing += [name for name in _ADDRESS_REQUIRED if getattr(info, name) is None]
    return missing


def package_weight_lb(info: PickupInfo) -> float | None:
    """Tổng `quantity × weight_each` quy ra pound; `None` nếu có nhóm chưa đủ số."""
    total = 0.0
    for line in info.packages:
        if line.quantity is None or line.weight_each is None:
            return None
        quantity = parse_number(line.quantity.value)
        weight = parse_number(line.weight_each.value)
        if quantity is None or weight is None:
            return None
        total += quantity * weight * (LB_PER_KG if line.weight_unit == "kg" else 1)
    return total if info.packages else None


def stated_weight_lb(info: PickupInfo) -> float | None:
    """Tổng cân ghi trong thư hoặc chứng từ, quy ra pound."""
    if info.total_weight is None:
        return None
    weight = parse_number(info.total_weight.value)
    if weight is None:
        return None
    return weight * (LB_PER_KG if info.total_weight_unit == "kg" else 1)


def total_weight_lb(info: PickupInfo) -> float | None:
    """Tổng cân (pound): tính từ từng kiện, không đủ thì lấy tổng ghi sẵn.

    Tổng ghi trong email thắng số tính có dùng giá trị từ chứng từ.
    """
    from_file = any(
        item is not None and item.filename is not None
        for line in info.packages
        for item in (line.quantity, line.weight_each)
    )
    if from_file and info.total_weight is not None and info.total_weight.filename is None:
        return stated_weight_lb(info)
    computed = package_weight_lb(info)
    return computed if computed is not None else stated_weight_lb(info)


class DocumentCandidate(BaseModel):
    """Một file đính kèm có thể đưa cho model đọc."""

    email_id: int
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    sent_at: datetime | None


class PickupRecord(BaseModel):
    """Kết quả trích xuất đã lưu của một shipment."""

    code: str
    info: PickupInfo
    model: str
    prompt_version: str
    guide_version: str
    created_at: datetime


class PickupRepository:
    """Đọc và ghi bảng `pickup_extractions` (SQL thuần)."""

    def __init__(self, conn: Connection[DictRow]) -> None:
        """Khởi tạo với kết nối trả hàng dạng dict."""
        self._conn = conn

    def save_result(
        self,
        code: str,
        info: PickupInfo,
        *,
        model: str,
        prompt_version: str,
        guide_version: str,
    ) -> None:
        """Ghi kết quả, đè bản cũ của shipment.

        Raises:
            LookupError: Không có shipment này.

        """
        row = self._conn.execute(
            "SELECT id FROM shipments WHERE code = %s", (code.upper(),)
        ).fetchone()
        if row is None:
            raise LookupError(f"Không có shipment {code.upper()}")
        self._conn.execute(
            "INSERT INTO pickup_extractions "
            "(shipment_id, info, model, prompt_version, guide_version) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (shipment_id) DO UPDATE SET "
            "info = EXCLUDED.info, model = EXCLUDED.model, "
            "prompt_version = EXCLUDED.prompt_version, "
            "guide_version = EXCLUDED.guide_version, created_at = now()",
            (row["id"], Jsonb(info.model_dump(mode="json")), model, prompt_version, guide_version),
        )

    def get(self, code: str) -> PickupRecord | None:
        """Kết quả đã lưu; `None` nếu chưa có."""
        row = self._conn.execute(
            "SELECT s.code, p.info, p.model, p.prompt_version, p.guide_version, p.created_at "
            "FROM pickup_extractions p JOIN shipments s ON s.id = p.shipment_id "
            "WHERE s.code = %s",
            (code.upper(),),
        ).fetchone()
        return None if row is None else PickupRecord.model_validate(row)

    def attachments_for(self, email_ids: Collection[int]) -> list[DocumentCandidate]:
        """File đính kèm của các email này."""
        rows = self._conn.execute(
            "SELECT a.email_id, a.filename, a.content_type, a.size_bytes, a.sha256, e.sent_at "
            "FROM attachments a JOIN emails e ON e.id = a.email_id "
            "WHERE a.email_id = ANY(%s::bigint[]) ORDER BY a.id",
            (list(email_ids),),
        ).fetchall()
        return [DocumentCandidate.model_validate(row) for row in rows]

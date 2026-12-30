"""Dữ liệu cho khung "Thông tin pickup" (`pickup_extraction_spec.md` mục 6.4)."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from falcon.backend.shipments.destination import Destination
from falcon.backend.shipments.pickup import (
    PackageLine,
    PickupInfo,
    PickupRecord,
    PickupRequest,
    Sourced,
    total_weight_lb,
)
from falcon.backend.shipments.quotes import SiteQuotes
from falcon.backend.shipments.truckers import is_recommended
from falcon.frontend.formatting import format_full_datetime

_ADDRESS = (
    ("company", "Công ty"),
    ("street", "Đường"),
    ("city", "Thành phố"),
    ("state", "Bang"),
    ("zip_code", "ZIP"),
)
_OPTIONAL = (
    ("contact_name", "Người liên hệ"),
    ("phone", "Điện thoại"),
    ("email", "Email"),
    ("ready_date", "Ngày sẵn hàng"),
    ("pickup_hours", "Giờ lấy hàng"),
    ("reference", "Số reference"),
    ("commodity", "Tên hàng"),
    ("hazmat", "Hazmat"),
    ("stackable", "Xếp chồng"),
    ("transport_note", "Ghi chú vận chuyển"),
)

_MISSING_LABELS = {
    "packages": "số kiện",
    "dimensions": "kích thước",
    "weight": "cân nặng",
    "street": "đường",
    "city": "thành phố",
    "state": "bang",
    "zip_code": "ZIP",
}


class FieldView(BaseModel):
    """Một dòng của khung: giá trị (`None` là trống) và nơi lấy ra."""

    label: str
    value: str | None = None
    email_id: int | None = None
    number: int | None = None
    filename: str | None = None
    verified: bool = True
    from_signature: bool = False
    from_email: bool = True  # False: giá trị từ bảng kho, không ghi nguồn


class DestinationView(BaseModel):
    """Mục "Giao tới": sân bay đi và kho."""

    airport: FieldView | None = None
    warehouses: list[list[FieldView]] = []
    problem: str = ""


class QuoteRow(BaseModel):
    """Một mức giá trong bảng Báo giá."""

    site: str
    carrier: str
    price: str
    transit_days: int | None = None
    recommended: bool = False  # hãng trong danh sách được gợi ý


class ShotView(BaseModel):
    """Ảnh trang kết quả của một web."""

    site: str
    urls: list[str]


class QuotesView(BaseModel):
    """Mục "Báo giá": giá mọi web gộp lại, rẻ trước."""

    rows: list[QuoteRow] = []
    sources: list[str] = []  # mỗi web một dòng: hỏi lúc nào, ghi chú
    inputs: list[str] = []  # giá trị đã điền vào form, không lặp
    shots: list[ShotView] = []


class QuoteForm(BaseModel):
    """Nút "Lấy giá": ba giá trị user chọn, và yêu cầu đang có."""

    missing: list[str] = []  # khác rỗng thì không hỏi giá được
    ship_date: str = ""  # YYYY-MM-DD
    stackable: bool | None = None  # None: email không nói, user phải chọn
    freight_class: str = ""
    classes: list[str] = []
    status: Literal["idle", "pending", "running", "failed"] = "idle"
    error: str = ""


class PickupView(BaseModel):
    """Nội dung mảnh HTML của khung pickup."""

    status: Literal["idle", "pending", "running", "failed"]
    error: str = ""
    has_result: bool = False
    packages: list[list[FieldView]] = []
    total_weight: str | None = None
    stated_weight: FieldView | None = None
    address: list[FieldView] = []
    others: list[FieldView] = []
    destination: DestinationView | None = None  # None: không đọc được
    quotes: QuotesView | None = None  # None: không đọc được
    quote_form: QuoteForm | None = None  # None: chưa trích pickup hoặc không tra được kho
    missing: list[str] = []
    conflicts: list[str] = []
    skipped_files: list[str] = []
    model: str = ""
    extracted_at: datetime | None = None


def build_pickup_view(
    record: PickupRecord | None,
    request: PickupRequest | None,
    numbers: Mapping[int, int],
) -> PickupView:
    """Ghép kết quả đã lưu và yêu cầu đang có; `numbers` là `email_id -> #n`."""
    view = PickupView(
        status=request.status if request else "idle", error=request.error if request else ""
    )
    if record is None:
        return view
    info = record.info
    total = total_weight_lb(info)
    view.has_result = True
    view.packages = [_package(line, numbers) for line in info.packages]
    view.total_weight = None if total is None else f"{total:.0f} lb"
    view.stated_weight = _stated_weight(info, numbers)
    view.address = [_field(label, getattr(info, name), numbers) for name, label in _ADDRESS]
    view.others = [
        _field(label, getattr(info, name), numbers)
        for name, label in _OPTIONAL
        if getattr(info, name) is not None
    ]
    view.missing = [_MISSING_LABELS.get(name, name) for name in info.missing]
    view.conflicts = info.conflicts
    view.skipped_files = info.skipped_files
    view.model = record.model
    view.extracted_at = record.created_at
    return view


def quotes_view(quotes: Sequence[SiteQuotes], recommended: Sequence[str] = ()) -> QuotesView:
    """Gộp giá của các web, xếp từ rẻ tới đắt."""
    options = sorted(
        ((option.price, site.site, option) for site in quotes for option in site.options),
        key=lambda item: (item[0], item[1], item[2].carrier),
    )
    return QuotesView(
        rows=[
            QuoteRow(
                site=site,
                carrier=option.carrier,
                price=f"${price:,.2f}",
                transit_days=option.transit_days,
                recommended=is_recommended(option.carrier, recommended),
            )
            for price, site, option in options
        ],
        sources=[
            f"{q.site}: hỏi lúc {format_full_datetime(q.quoted_at)}, "
            f"ngày lấy {q.ship_date:%d/%m/%Y}." + (f" {q.note}" if q.note else "")
            for q in quotes
        ],
        inputs=list(dict.fromkeys(q.inputs for q in quotes)),
    )


def destination_view(result: Destination, email_ids: Mapping[int, int]) -> DestinationView:
    """Ghép mục "Giao tới"; `email_ids` là `#n -> email_id`."""
    airport = None
    if result.source_number is not None:
        airport = FieldView(
            label="Sân bay đi",
            value=" / ".join(result.airports),
            email_id=email_ids[result.source_number],
            number=result.source_number,
        )
    warehouses = [
        [
            FieldView(label=label, value=value, from_email=False)
            for label, value in (
                ("Kho", w.name),
                ("Đường", w.street),
                ("Thành phố", w.city),
                ("Bang", w.state),
                ("ZIP", w.zip_code),
                ("Điện thoại", w.phone),
                ("Email", ", ".join(w.emails)),
            )
            if value
        ]
        for w in result.warehouses
    ]
    return DestinationView(airport=airport, warehouses=warehouses, problem=result.problem)


def _field(
    label: str, item: Sourced | None, numbers: Mapping[int, int], unit: str | None = None
) -> FieldView:
    if item is None:
        return FieldView(label=label)
    number = None if item.email_id is None else numbers.get(item.email_id)
    return FieldView(
        label=label,
        value=f"{item.value} {unit}" if unit else item.value,
        email_id=item.email_id,
        number=number,
        filename=item.filename,
        verified=item.verified,
        from_signature=item.from_signature,
    )


def _package(line: PackageLine, numbers: Mapping[int, int]) -> list[FieldView]:
    size_unit = line.dimension_unit
    return [
        _field("Số lượng", line.quantity, numbers),
        _field("Bao bì", line.packaging, numbers),
        _field("Dài", line.length, numbers, size_unit),
        _field("Rộng", line.width, numbers, size_unit),
        _field("Cao", line.height, numbers, size_unit),
        _field("Cân mỗi kiện", line.weight_each, numbers, line.weight_unit),
    ]


def _stated_weight(info: PickupInfo, numbers: Mapping[int, int]) -> FieldView | None:
    if info.total_weight is None:
        return None
    return _field("Tổng ghi sẵn", info.total_weight, numbers, info.total_weight_unit)

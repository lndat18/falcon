"""Hàng đợi hỏi giá và cách dựng giá trị điền form từ thông tin pickup (`quoting_spec.md`)."""

import math
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from psycopg import Connection
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from falcon.backend.portals.base import QuoteRequest, freight_class
from falcon.backend.shipments.destination import Destination
from falcon.backend.shipments.pickup import LB_PER_KG, PickupInfo, parse_number, total_weight_lb

_IN_PER_CM = 1 / 2.54
_NOT_HAZMAT = re.compile(r"\s*(no\b|non|not\b|false|n/?a\b|không)", re.IGNORECASE)
_NO = re.compile(r"\s*(no\b|non|not\b|false|không)|.*\b(do not|don't|cannot|not)\b", re.IGNORECASE)
# Danh sách bao bì của các web chỉ có loại chung: "Wooden Crate" phải chọn "Crate".
_PACKAGING = re.compile(
    r"\b(pallet|skid|crate|carton|case|box|drum|bundle|bag|bale|pail|cylinder)(?:e?s)?\b",
    re.IGNORECASE,
)


def packaging_type(text: str) -> str:
    """Loại bao bì theo tên các web dùng; loại lạ thì giữ nguyên chữ trong email."""
    known = _PACKAGING.search(text)
    return known.group(1).title() if known else text.strip().rstrip("s").title()


@dataclass(frozen=True)
class QuoteDraft:
    """Giá trị lấy được cho form; `missing` khác rỗng thì không hỏi giá được."""

    missing: tuple[str, ...]
    fields: dict[str, object]
    stackable: bool | None
    freight_class: str

    def request(self, ship_date: date, stackable: bool, freight_class_: str) -> QuoteRequest:
        """Ghép ba giá trị user chọn trên form."""
        if self.missing:
            raise ValueError("Missing: " + ", ".join(self.missing))
        return QuoteRequest.model_validate(
            self.fields
            | {"ship_date": ship_date, "stackable": stackable, "freight_class": freight_class_}
        )


def next_business_day(today: date) -> date:
    """Ngày thường kế tiếp (không tính ngày lễ)."""
    day = today + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def quote_draft(shipment: str, info: PickupInfo, destination: Destination) -> QuoteDraft:
    """Đổi thông tin pickup và kho giao thành giá trị điền form (đơn vị in, lb)."""
    missing: list[str] = []
    fields: dict[str, object] = {"shipment": shipment}
    if info.hazmat is not None and not _NOT_HAZMAT.match(info.hazmat.value):
        missing.append("hazmat: request quotes manually")
    if len(info.packages) != 1:
        missing.append(
            "package dimensions"
            if not info.packages
            else "multiple package groups not supported yet"
        )
    else:
        line = info.packages[0]
        quantity = None if line.quantity is None else parse_number(line.quantity.value)
        if quantity is None or quantity < 1 or quantity != int(quantity):
            missing.append("quantity")
        fields["quantity"] = int(quantity or 0)
        fields["packaging"] = "" if line.packaging is None else packaging_type(line.packaging.value)
        if not fields["packaging"]:
            missing.append("packaging")
        factor = _IN_PER_CM if line.dimension_unit == "cm" else 1
        for name, label in (("length", "length"), ("width", "width"), ("height", "height")):
            item = getattr(line, name)
            value = None if item is None else parse_number(item.value)
            if not value:
                missing.append(label)
            fields[f"{name}_in"] = math.ceil((value or 0) * factor * 100) / 100
        weight = None if line.weight_each is None else parse_number(line.weight_each.value)
        if weight is not None:
            weight *= LB_PER_KG if line.weight_unit == "kg" else 1
        elif (total := total_weight_lb(info)) is not None and quantity:
            weight = total / quantity
        if not weight:
            missing.append("weight")
        fields["weight_lb"] = round(weight or 0, 2)
    if info.zip_code is None:
        missing.append("pickup ZIP")
    else:
        fields["origin_zip"] = info.zip_code.value.strip()[:5]
    zips = {w.zip_code.strip()[:5] for w in destination.warehouses if w.zip_code}
    if len(zips) != 1:
        missing.append("delivery warehouse (ZIP)")
    else:
        fields["dest_zip"] = zips.pop()
    commodity = info.commodity.value if info.commodity else "General freight"
    fields["description"] = commodity[:60]
    stackable = None if info.stackable is None else not _NO.match(info.stackable.value)
    suggested = ""
    if not missing:
        suggested = freight_class(
            *(float(str(fields[k])) for k in ("length_in", "width_in", "height_in", "weight_lb"))
        )
    return QuoteDraft(tuple(missing), fields, stackable, suggested)


class QuoteJob(BaseModel):
    """Yêu cầu hỏi giá đang chờ, đang chạy hoặc đã lỗi."""

    status: Literal["pending", "running", "failed"]
    error: str = ""


class QuoteRequestRepository:
    """Đọc và ghi bảng `quote_requests` (SQL thuần)."""

    def __init__(self, conn: Connection[DictRow]) -> None:
        """Khởi tạo với kết nối trả hàng dạng dict."""
        self._conn = conn

    def request(self, request: QuoteRequest) -> None:
        """Tạo yêu cầu; đang chờ hoặc đang chạy thì giữ nguyên."""
        self._conn.execute(
            "INSERT INTO quote_requests (shipment_id, status, request) "
            "SELECT id, 'pending', %s FROM shipments WHERE code = %s "
            "ON CONFLICT (shipment_id) DO UPDATE SET status = 'pending', error = '', "
            "request = EXCLUDED.request, requested_at = now(), started_at = NULL "
            "WHERE quote_requests.status = 'failed'",
            (Jsonb(request.model_dump(mode="json")), request.shipment.upper()),
        )

    def get(self, code: str) -> QuoteJob | None:
        """Yêu cầu hiện có của shipment."""
        row = self._conn.execute(
            "SELECT r.status, r.error FROM quote_requests r "
            "JOIN shipments s ON s.id = r.shipment_id WHERE s.code = %s",
            (code.upper(),),
        ).fetchone()
        return None if row is None else QuoteJob.model_validate(row)

    def claim_next(self, stale_after: timedelta = timedelta(minutes=20)) -> QuoteRequest | None:
        """Nhận yêu cầu cũ nhất đang chờ (hoặc chạy dở quá `stale_after`)."""
        row = self._conn.execute(
            "UPDATE quote_requests SET status = 'running', started_at = now() "
            "WHERE shipment_id = (SELECT shipment_id FROM quote_requests "
            "WHERE status = 'pending' OR (status = 'running' AND started_at < now() - %s) "
            "ORDER BY requested_at LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING request",
            (stale_after,),
        ).fetchone()
        return None if row is None else QuoteRequest.model_validate(row["request"])

    def finish(self, code: str, error: str = "") -> None:
        """Xong không lỗi thì xóa; có lỗi thì giữ lại kèm thông báo."""
        where = "WHERE shipment_id = (SELECT id FROM shipments WHERE code = %s)"
        if error:
            self._conn.execute(
                f"UPDATE quote_requests SET status = 'failed', error = %s {where}",
                (error, code.upper()),
            )
        else:
            self._conn.execute(f"DELETE FROM quote_requests {where}", (code.upper(),))

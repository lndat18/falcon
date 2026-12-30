"""Kho giao hàng của một shipment: sân bay đi trong bảng báo giá, rồi tra bảng kho.

Đọc thân HTML thô (gồm cả thư cũ được trích dẫn), không dùng LLM (`warehouses_spec.md` mục 3).
"""

import re
from collections.abc import Mapping, Sequence
from html.parser import HTMLParser

from pydantic import BaseModel

from falcon.backend.shipments.ai_groups import AiGroup
from falcon.backend.shipments.models import EmailView
from falcon.backend.shipments.parties import Channel, PartyDirectory, group_email
from falcon.backend.shipments.warehouses import Warehouse

_LABEL = re.compile(r"airport\s+of\s+departure\W*", re.IGNORECASE)
_CODE = re.compile(r"\b[A-Z]{3}\b")


class Destination(BaseModel):
    """Kết quả tra kho giao hàng."""

    source_number: int | None = None  # `#n` của email chứa bảng báo giá
    airports: list[str] = []  # nhiều hơn một mã: user phải chọn
    warehouses: list[Warehouse] = []  # kho của sân bay, chỉ khi có đúng một mã

    @property
    def problem(self) -> str:
        """Vì sao chưa ra được kho; rỗng nếu đã có."""
        if self.source_number is None:
            return "No agency email has a rate table; please tell me the departure airport."
        if len(self.airports) > 1:
            return "The rate table lists several airports; please choose one."
        if not self.warehouses:
            return f"No warehouse in the warehouse table for {self.airports[0]}."
        return ""


class _Cells(HTMLParser):
    """Chữ của từng ô bảng theo thứ tự xuất hiện; chữ trong bảng lồng chỉ thuộc ô trong cùng."""

    def __init__(self) -> None:
        super().__init__()
        self.cells: list[str] = []
        self._open: list[int] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("td", "th"):
            self._open.append(len(self.cells))
            self.cells.append("")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._open:
            self._open.pop()

    def handle_data(self, data: str) -> None:
        if self._open:
            self.cells[self._open[-1]] += data


def departure_airports(html: str) -> list[str]:
    """Mã sân bay ở ô ngay sau mọi ô "Airport of Departure", bỏ trùng, từ trên xuống."""
    parser = _Cells()
    parser.feed(html)
    parser.close()
    cells = [" ".join(cell.split()) for cell in parser.cells]
    codes: dict[str, None] = {}
    for label, value in zip(cells, cells[1:], strict=False):
        if _LABEL.fullmatch(label):
            codes.update(dict.fromkeys(_CODE.findall(value)))
    return list(codes)


def find_destination(
    agency_emails: Sequence[tuple[int, str]], warehouses: Sequence[Warehouse]
) -> Destination:
    """Tìm kho từ email agency đầu tiên có bảng báo giá.

    Args:
        agency_emails: Cặp (`#n`, thân HTML thô) của email nhóm agency, cũ nhất trước.
        warehouses: Bảng kho.

    Returns:
        `Destination`; rỗng nếu không email nào có bảng.

    """
    for number, html in agency_emails:
        airports = departure_airports(html)
        if airports:
            matched = (
                [w for w in warehouses if w.airport == airports[0]] if len(airports) == 1 else []
            )
            return Destination(source_number=number, airports=airports, warehouses=matched)
    return Destination()


def shipment_destination(
    numbered: Mapping[int, EmailView],
    *,
    gold: Mapping[int, Channel],
    directory: PartyDirectory,
    ai: Mapping[int, AiGroup],
    warehouses: Sequence[Warehouse],
) -> Destination:
    """`find_destination` trên email nhóm agency: nhãn người duyệt, rồi code, rồi AI chắc chắn.

    Args:
        numbered: `#n` -> email, như trên web.
        gold: Nhãn người duyệt theo `email_id`.
        directory: Bảng tra nhóm.
        ai: Nhóm AI theo `email_id`.
        warehouses: Bảng kho.

    """

    def is_agency(email: EmailView) -> bool:
        group = gold.get(email.id) or group_email(email, directory).group
        if group is None:
            guess = ai.get(email.id)
            group = guess.party if guess is not None and guess.applied else None
        return group == Channel.AGENCY

    agency = [(n, e.body_html) for n, e in sorted(numbered.items()) if is_agency(e)]
    return find_destination(agency, warehouses)

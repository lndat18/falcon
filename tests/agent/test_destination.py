"""Kho giao hàng từ bảng báo giá (warehouses_spec.md mục 3). Dữ liệu bịa hoàn toàn."""

from falcon.backend.shipments.destination import Destination, departure_airports, find_destination
from falcon.backend.shipments.warehouses import Warehouse

ORD = Warehouse(
    airport="ORD", name="Example", street="1 A St", city="B", state="IL", zip_code="60000"
)


def quote(value: str) -> str:
    return (
        "<table><tr><td><p>Airport of\n Departure:</p></td><td><b>" + value + "</b></td></tr>"
        "<tr><td>Airport of Destination</td><td>DEL</td></tr></table>"
    )


def test_reads_cell_after_label_including_quoted_history() -> None:
    html = f"<div>Hi</div><blockquote>{quote('ORD')}<blockquote>{quote('ORD')}</blockquote>"

    assert departure_airports(html) == ["ORD"]


def test_keeps_every_different_code() -> None:
    assert departure_airports(quote("ORD / JFK") + quote("SFO")) == ["ORD", "JFK", "SFO"]


def test_uses_first_agency_email_with_table() -> None:
    result = find_destination([(1, "<p>Hi</p>"), (4, quote("ORD")), (9, quote("JFK"))], [ORD])

    assert result == Destination(source_number=4, airports=["ORD"], warehouses=[ORD])


def test_two_codes_or_unknown_airport_give_no_warehouse() -> None:
    assert find_destination([(1, quote("ORD JFK"))], [ORD]).warehouses == []
    assert find_destination([(1, quote("LAX"))], [ORD]).warehouses == []


def test_no_table() -> None:
    assert find_destination([(1, "Airport of Departure: ORD")], [ORD]) == Destination()


def test_problem_explains_missing_warehouse() -> None:
    assert find_destination([(1, quote("ORD"))], [ORD]).problem == ""
    assert "LAX" in find_destination([(1, quote("LAX"))], [ORD]).problem

"""Phần code thuần của việc lấy giá (quoting_spec.md): class, form, đọc giá, giới hạn agent."""

from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from falcon.agent.quoting.guard import may_click, seen_on_page
from falcon.agent.quoting.runner import Browser, _capture, _stream, run_request
from falcon.backend.portals.base import PortalError, freight_class
from falcon.backend.portals.exfreight import parse_rows
from falcon.backend.portals.myunishippers import parse_offers
from falcon.backend.portals.shiprite import ShipRite, parse_tokens
from falcon.backend.shipments.destination import Destination
from falcon.backend.shipments.pickup import PackageLine, PickupInfo, Sourced
from falcon.backend.shipments.quote_progress import (
    add_step,
    live_frame,
    progress_shot,
    read_progress,
    reset_progress,
)
from falcon.backend.shipments.quote_requests import next_business_day, packaging_type, quote_draft
from falcon.backend.shipments.warehouses import Warehouse


def test_freight_class_from_density() -> None:
    assert freight_class(26, 19, 23, 319) == "55"
    assert freight_class(12, 12, 12, 50) == "50"
    assert freight_class(48, 40, 48, 40) == "400"


def test_next_business_day_skips_weekend() -> None:
    assert next_business_day(date(2026, 12, 29)) == date(2026, 12, 30)
    assert next_business_day(date(2027, 1, 1)) == date(2027, 1, 4)


def _value(text: str) -> Sourced:
    return Sourced(value=text, quote=text)


def _destination() -> Destination:
    warehouse = Warehouse(airport="JFK", name="Kho", zip_code="11434", street="1 A", city="B",
                          state="NY")  # fmt: skip
    return Destination(warehouses=[warehouse])


def _info(**changes: object) -> PickupInfo:
    line = PackageLine(
        quantity=_value("2"),
        packaging=_value("crates"),
        length=_value("100"),
        width=_value("50"),
        height=_value("50"),
        weight_each=_value("100"),
        dimension_unit="cm",
        weight_unit="kg",
    )
    return PickupInfo(packages=[line], zip_code=_value("24382-1234"), **changes)


def test_draft_converts_units() -> None:
    draft = quote_draft("AE-1", _info(), _destination())

    assert draft.missing == ()
    assert draft.stackable is None
    request = draft.request(date(2026, 1, 5), False, draft.freight_class)
    assert (request.quantity, request.packaging, request.origin_zip) == (2, "Crate", "24382")
    assert (request.length_in, request.weight_lb) == (39.38, 220.46)


@pytest.mark.parametrize(("text", "expected"), [("No", False), ("Do not stack", False),
                                                 ("Yes", True)])  # fmt: skip
def test_draft_reads_stackable(text: str, expected: bool) -> None:
    assert quote_draft("AE-1", _info(stackable=_value(text)), _destination()).stackable is expected


def test_hazmat_and_missing_warehouse_block_the_request() -> None:
    draft = quote_draft("AE-1", _info(hazmat=_value("UN1993")), Destination())

    assert len(draft.missing) == 2
    with pytest.raises(ValueError, match="Missing"):
        draft.request(date(2026, 1, 5), True, "55")


def test_shiprite_tokens() -> None:
    tokens = ["IMG PYLE", "IMG FWRA", "4 days", "$1.00", "$2.00", "$3.00", "$6.00", "TSA",
              "4 days", "$1.00", "$2.00", "$4.00", "$7.00", "IMG AVRT", "Spot Rate Expires",
              "4 days", "$1.00", "$0.00", "$1.00", "$1,002.00"]  # fmt: skip

    options = parse_tokens(tokens)

    assert [(o.carrier, o.price) for o in options] == [
        ("Forward Air (TSA)", Decimal("6.00")),
        ("Forward Air (TSA, Guaranteed)", Decimal("7.00")),
        ("Averitt (spot rate)", Decimal("1002.00")),
    ]


def test_exfreight_rows_and_myunishippers_offers() -> None:
    rows = parse_rows([{"carrier": "Saia (DSAIA)", "price": "$1,523.13 details", "days": "5d"}])
    assert (rows[0].carrier, rows[0].price, rows[0].transit_days) == ("Saia", Decimal("1523.13"), 5)

    offer = {
        "primaryVendor": {"preferredName": "XPO"},
        "totalOfferPrice": {"value": 302.7},
        "offeredProductList": [
            {"shopRQShipment": {"timeInTransit": {"serviceLevel": "GUARANTEED", "transitDays": 2}}}
        ],
    }
    parsed = parse_offers({"response": {"offerList": [offer]}})
    assert (parsed[0].carrier, parsed[0].price) == ("XPO (Guaranteed)", Decimal("302.7"))


@pytest.mark.parametrize(
    "name", ["Book Now", "Book this quote", "Schedule Pickup", "Pay", "Select Quote", "Log Out"]
)
def test_agent_cannot_click_risky_buttons(name: str) -> None:
    assert not may_click("button", name)


def test_agent_can_click_quote_buttons_and_wanted_options() -> None:
    assert may_click("button", "GET QUOTE")
    assert may_click("option", "Crate", ("Crate",))
    assert not may_click("option", "Liftgate", ("Crate",))
    assert not may_click("checkbox", "Get quote")
    assert not may_click("button", "Continue")


def test_agent_offers_must_be_on_the_page() -> None:
    page = "XPO Logistics $1,228.90 2 days"

    assert seen_on_page("XPO Logistics (Guaranteed)", "1228.9", page)
    assert not seen_on_page("XPO Logistics", "228.90", page)
    assert not seen_on_page("Estes", "1228.90", page)


def test_progress_keeps_order_and_only_serves_recorded_shots(tmp_path: Path) -> None:
    add_step(tmp_path, "ae-1", "ShipRite", "code", "mở trang")
    add_step(tmp_path, "AE-1", "ShipRite", "agent", "bấm nút", image=b"jpeg")

    steps = read_progress(tmp_path, "AE-1")

    assert [(s.actor, s.text, s.shot) for s in steps] == [
        ("code", "mở trang", None),
        ("agent", "bấm nút", "step-002.jpg"),
    ]
    assert progress_shot(tmp_path, "AE-1", "step-002.jpg") is not None
    assert progress_shot(tmp_path, "AE-1", "progress.json") is None
    reset_progress(tmp_path, "AE-1")
    assert read_progress(tmp_path, "AE-1") == []


def test_live_frame_is_hidden_until_past_login(tmp_path: Path) -> None:
    context, page = MagicMock(), MagicMock()
    page.url = ShipRite.url
    page.locator.return_value.first.is_visible.return_value = False
    session = context.new_cdp_session.return_value
    show_live = _stream(context, page, ShipRite(), tmp_path, "AE-1")
    frame = session.on.call_args.args[1]
    event = {"sessionId": 1, "data": "anBlZw=="}

    frame(event)
    assert live_frame(tmp_path, "AE-1") is None
    show_live(True)
    frame(event)
    assert live_frame(tmp_path, "AE-1") == b"jpeg"
    show_live(False)
    assert live_frame(tmp_path, "AE-1") is None
    show_live(True)
    page.locator.return_value.first.is_visible.return_value = True
    frame(event)
    assert live_frame(tmp_path, "AE-1") is None
    reset_progress(tmp_path, "AE-1")
    assert live_frame(tmp_path, "AE-1") is None


def test_capture_skips_the_login_page() -> None:
    page = MagicMock()
    page.url = ShipRite.url
    page.locator.return_value.first.is_visible.return_value = True

    assert _capture(ShipRite(), page) is None
    page.screenshot.assert_not_called()


def test_browser_relaunches_after_chrome_is_closed() -> None:
    launched: list[MagicMock] = []

    def launch() -> MagicMock:
        launched.append(MagicMock())
        return launched[-1]

    browser = Browser(launch)
    first = browser.get()
    assert browser.get() is first

    launched[0].new_page.side_effect = RuntimeError("closed")
    assert browser.get() is not first
    assert len(launched) == 2


def test_tabs_stay_open_for_debugging(tmp_path: Path) -> None:
    pages = [MagicMock(), MagicMock()]
    context = MagicMock()
    context.new_page.side_effect = pages
    portals = [MagicMock(site=name, url=ShipRite.url) for name in ("A", "B")]
    for portal in portals:
        portal.open.side_effect = PortalError("lỗi")

    run_request(context, MagicMock(shipment="AE-1"), "", tmp_path, "", portals, minimize=False)

    for page in pages:
        page.close.assert_not_called()


@pytest.mark.parametrize(
    ("text", "expected"),
    [("Wooden Crate", "Crate"), ("boxes", "Box"), ("PALLETS", "Pallet"), ("Gaylords", "Gaylord")],
)
def test_packaging_uses_the_general_type(text: str, expected: str) -> None:
    assert packaging_type(text) == expected

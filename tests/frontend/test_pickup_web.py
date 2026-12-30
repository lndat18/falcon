"""Khung pickup trên web: route và mảnh HTML (`pickup_extraction_spec.md` mục 6.3, 6.4).

Repository giả, dữ liệu bịa. `falcon.frontend.app` dùng các tên `ShipmentRepository`,
`GoldRepository`, `AiGroupRepository`, `PickupRepository`, `load_party_directory`.
Phần JavaScript (hỏi lại mỗi 3 giây, chọn email thì ẩn khung) không kiểm được ở đây.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest
from fastapi.testclient import TestClient

from falcon.backend.shipments.models import EmailView, ShipmentDetail
from falcon.backend.shipments.parties import Channel, PartyDirectory
from falcon.backend.shipments.pickup import PackageLine, PickupInfo, PickupRecord, Sourced
from falcon.frontend.app import create_app

CODE = "AE-10001"
URL = f"/shipments/{CODE}/pickup"
CREATED = datetime(2026, 11, 5, 14, 30, tzinfo=UTC)
XSS = "<script>alert(1)</script>"
EMPTY = "—"
OPTIONAL = {
    "contact_name": "Pat Sample",
    "phone": "555-010-2233",
    "email": "pat@acme-widgets.example",
    "ready_date": "Nov 9",
    "pickup_hours": "9am-4pm",
    "reference": "PO-7781",
    "commodity": "widget parts",
    "hazmat": "non-hazmat",
    "stackable": "not stackable",
    "transport_note": "liftgate needed",
}
_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta"})


class FakePool:
    @contextmanager
    def connection(self) -> Iterator[None]:
        yield None


def _email(id_: int, sent_at: datetime | None) -> EmailView:
    return EmailView(
        id=id_,
        subject=f"subject {id_}",
        from_addr="pat@acme-widgets.example",
        to_addrs=["ops@baylinkusa.com"],
        cc_addrs=[],
        sent_at=sent_at,
        body_text="body",
        attachments=[],
    )


# Số trên trang xếp theo (sent_at, id), không có giờ đứng đầu: 30 là #1, 10 là #2, 20 là #3.
EMAILS = [
    _email(10, datetime(2026, 11, 2, 9, 0, tzinfo=UTC)),
    _email(20, datetime(2026, 11, 3, 9, 0, tzinfo=UTC)),
    _email(30, None),
]


class FakeShipments:
    def __init__(self, conn: object) -> None:
        pass

    def get_shipment_detail(self, code: str) -> ShipmentDetail | None:
        if code.upper() != CODE:
            return None
        return ShipmentDetail(code=CODE, emails=list(EMAILS))

    def get_sync_status(self) -> None:
        return None

    def count_unassigned_unread(self) -> int:
        return 0


class FakeGold:
    def __init__(self, conn: object) -> None:
        pass

    def get_labels(self, code: str) -> dict[int, Channel]:
        return {}

    def is_holdout(self, code: str) -> bool:
        return False


class FakeAi:
    def __init__(self, conn: object) -> None:
        pass

    def get_for_shipment(self, code: str) -> dict[int, object]:
        return {}


class FakePickup:
    record: ClassVar[PickupRecord | None] = None
    # `PickupRequest` chỉ import trong helper để các test khác vẫn thu thập được.
    pending: ClassVar[Any] = None
    requested: ClassVar[list[str]] = []

    def __init__(self, conn: object) -> None:
        pass

    def get(self, code: str) -> PickupRecord | None:
        return FakePickup.record if code.upper() == CODE else None

    def clear(self, code: str) -> None:
        type(self).record = None
        type(self).pending = None

    def get_request(self, code: str) -> Any:
        return FakePickup.pending if code.upper() == CODE else None

    def request(self, code: str) -> None:
        if code.upper() != CODE:
            raise LookupError(code)
        FakePickup.requested.append(code.upper())
        if FakePickup.pending is None or FakePickup.pending.status == "failed":
            FakePickup.pending = _request("pending")


def _request(status: str, error: str = "") -> Any:
    from falcon.backend.shipments.pickup import PickupRequest

    return PickupRequest.model_validate(
        {"code": CODE, "status": status, "error": error, "requested_at": CREATED}
    )


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> TestClient:
    monkeypatch.setattr("falcon.frontend.app.ShipmentRepository", FakeShipments)
    monkeypatch.setattr("falcon.frontend.app.GoldRepository", FakeGold)
    monkeypatch.setattr("falcon.frontend.app.AiGroupRepository", FakeAi)
    monkeypatch.setattr("falcon.frontend.app.PickupRepository", FakePickup, raising=False)
    monkeypatch.setattr(
        "falcon.frontend.app.load_party_directory", lambda *a, **k: PartyDirectory()
    )
    FakePickup.record = None
    FakePickup.pending = None
    FakePickup.requested = []
    return TestClient(create_app(cast("Any", FakePool()), tmp_path))


def _v(value: str, **changes: Any) -> Sourced:
    fields: dict[str, Any] = {"email_id": 20, "quote": value, "verified": True}
    return Sourced(value=value, **(fields | changes))


def _line(**changes: Any) -> PackageLine:
    fields: dict[str, Any] = {
        "quantity": _v("2"),
        "packaging": _v("pallets"),
        "length": _v("48"),
        "width": _v("40"),
        "height": _v("57"),
        "dimension_unit": "in",
        "weight_each": _v("262"),
        "weight_unit": "lb",
    }
    return PackageLine(**(fields | changes))


def _info(**changes: Any) -> PickupInfo:
    fields: dict[str, Any] = {
        "packages": [_line()],
        "company": _v("Acme Widgets"),
        "street": _v("120 Sample Harbor Rd"),
        "city": _v("Testville"),
        "state": _v("TX"),
        "zip_code": _v("75999"),
        "conflicts": ["CONFLICT-MARK"],
        "missing": ["MISSING-MARK"],
        "skipped_files": ["SKIPPED-MARK.docx"],
    }
    return PickupInfo(**(fields | changes))


def _store(info: PickupInfo, created_at: datetime = CREATED) -> None:
    FakePickup.record = PickupRecord(
        code=CODE,
        info=info,
        model="MODEL-MARK",
        prompt_version="p1",
        guide_version="g1",
        created_at=created_at,
    )


class _Dom(HTMLParser):
    """Mỗi phần tử kèm thuộc tính, chữ bên trong và các phần tử cha."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.elements: list[dict[str, Any]] = []
        self.texts: list[str] = []
        self._stack: list[dict[str, Any]] = []
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        element = {"tag": tag, "attrs": dict(attrs), "text": "", "parents": list(self._stack)}
        self.elements.append(element)
        if tag not in _VOID:
            self._stack.append(element)

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID:  # `<input />` không được đóng nhầm phần tử cha
            return
        while self._stack:
            if self._stack.pop()["tag"] == tag:
                return

    def handle_data(self, data: str) -> None:
        if any(e["tag"] in ("script", "style") for e in self._stack):
            return
        self.texts.append(data)
        for element in self._stack:
            element["text"] += data

    @property
    def text(self) -> str:
        return " ".join(" ".join(self.texts).split())

    def by_id(self, element_id: str) -> dict[str, Any]:
        (found,) = [e for e in self.elements if e["attrs"].get("id") == element_id]
        return found

    def body(self) -> dict[str, Any]:
        (found,) = [e for e in self.elements if _has_class(e, "pickup-body")]
        return found


def _has_class(element: dict[str, Any], name: str) -> bool:
    return name in (element["attrs"].get("class") or "").split()


def _fragment(client: TestClient) -> str:
    response = client.get(URL)
    assert response.status_code == 200, response.text
    return str(response.text)


def _label(element: dict[str, Any]) -> str:
    return " ".join(str(element["text"]).split())


def test_fragment_is_not_a_full_page(client: TestClient) -> None:
    """Mục 6.3, 6.4: mảnh HTML, gốc `pickup-body`, không có `<html>`."""
    response = client.get(URL)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<html" not in response.text.lower()
    assert _Dom(response.text).body()["parents"] == []


def test_fragment_idle_without_result(client: TestClient) -> None:
    """Mục 6.4: `idle`, "Not extracted yet.", nút "Extract" bấm được."""
    dom = _Dom(_fragment(client))
    assert dom.body()["attrs"]["data-status"] == "idle"
    assert "Not extracted yet." in dom.text
    button = dom.by_id("pickup-run")
    assert _label(button) == "Extract"
    assert "disabled" not in button["attrs"]


@pytest.mark.parametrize(
    ("status", "message"),
    [("pending", "Waiting for the extract service…"), ("running", "Extracting…")],
)
def test_fragment_while_waiting(client: TestClient, status: str, message: str) -> None:
    """Mục 6.4: `pending|running` thì có thông báo và nút bị khóa."""
    FakePickup.pending = _request(status)
    dom = _Dom(_fragment(client))
    assert dom.body()["attrs"]["data-status"] == status
    assert message in dom.text
    assert "disabled" in dom.by_id("pickup-run")["attrs"]
    assert "Not extracted yet." not in dom.text


def test_fragment_failed(client: TestClient) -> None:
    """Mục 6.4: "Lỗi: <error>", nút bấm lại được."""
    FakePickup.pending = _request("failed", "Chưa có email nhóm shipper gửi đến.")
    dom = _Dom(_fragment(client))
    assert dom.body()["attrs"]["data-status"] == "failed"
    assert "Error: Chưa có email nhóm shipper gửi đến." in dom.text
    assert "disabled" not in dom.by_id("pickup-run")["attrs"]


def test_fragment_shows_result(client: TestClient) -> None:
    """Mục 6.4: kiện hàng, tổng cân, địa chỉ, trường phụ, ba danh sách, model."""
    _store(_info(**{name: _v(value) for name, value in OPTIONAL.items()}))
    dom = _Dom(_fragment(client))
    assert dom.body()["attrs"]["data-status"] == "idle"
    assert _label(dom.by_id("pickup-run")) == "Extract again"
    assert "Not extracted yet." not in dom.text
    expected = [
        "pallets",
        "48",
        "40",
        "57",
        "262",
        "in",
        "524 lb",
        "Acme Widgets",
        "120 Sample Harbor Rd",
        "Testville",
        "TX",
        "75999",
        *OPTIONAL.values(),
        "Needs your input",
        "MISSING-MARK",
        "Conflicts",
        "CONFLICT-MARK",
        "Skipped files",
        "SKIPPED-MARK.docx",
        "MODEL-MARK",
    ]
    assert [value for value in expected if value not in dom.text] == []
    assert "Missing" not in dom.text  # mục 6.4: tiêu đề cũ được thay


def test_fragment_shows_extraction_time(client: TestClient) -> None:
    """Mục 6.4: có thời điểm trích xuất."""
    _store(_info())
    first = _fragment(client)
    _store(_info(), created_at=datetime(2026, 12, 20, 8, 7, tzinfo=UTC))
    assert _fragment(client) != first


def test_total_weight_is_converted_and_rounded(client: TestClient) -> None:
    """Mục 6.4: tổng cân theo `total_weight_lb`, làm tròn số nguyên; cân kiện kèm đơn vị."""
    line = _line(quantity=_v("1"), weight_each=_v("100"), weight_unit="kg")
    _store(_info(packages=[line]))
    text = _Dom(_fragment(client)).text
    assert "220 lb" in text
    assert "220.4" not in text
    assert "kg" in text


def test_total_weight_from_stated_total(client: TestClient) -> None:
    """Mục 6.4: không tính được từ kiện thì lấy tổng ghi sẵn."""
    _store(_info(packages=[_line(weight_each=None)], total_weight=_v("1,200")))
    assert "1200 lb" in _Dom(_fragment(client)).text.replace("1,200 lb", "1200 lb")


@pytest.mark.parametrize("status", ["pending", "running", "failed"])
def test_fragment_keeps_old_result(client: TestClient, status: str) -> None:
    """Mục 6.4: đã có kết quả thì vẫn hiện khi đang chạy lại hoặc lỗi."""
    _store(_info())
    FakePickup.pending = _request(status, "ERROR-MARK" if status == "failed" else "")
    dom = _Dom(_fragment(client))
    assert dom.body()["attrs"]["data-status"] == status
    assert "Testville" in dom.text
    assert "524 lb" in dom.text
    button = dom.by_id("pickup-run")
    assert _label(button) == "Extract again"
    assert ("disabled" in button["attrs"]) == (status != "failed")
    assert ("ERROR-MARK" in dom.text) == (status == "failed")


@pytest.mark.parametrize("name", ["company", "street", "city", "state", "zip_code"])
def test_empty_address_field_shows_dash(client: TestClient, name: str) -> None:
    """Mục 6.4: trường địa chỉ trống hiện "—"."""
    _store(_info())
    full = _fragment(client).count(EMPTY)
    _store(_info(**{name: None}))
    assert _fragment(client).count(EMPTY) == full + 1


@pytest.mark.parametrize(
    "name", ["quantity", "packaging", "length", "width", "height", "weight_each"]
)
def test_empty_package_field_shows_dash(client: TestClient, name: str) -> None:
    """Mục 6.4: trường kiện hàng trống hiện "—"."""
    stated = _v("524")
    _store(_info(total_weight=stated))
    full = _fragment(client).count(EMPTY)
    _store(_info(packages=[_line(**{name: None})], total_weight=stated))
    assert _fragment(client).count(EMPTY) == full + 1


def test_empty_optional_fields_are_hidden(client: TestClient) -> None:
    """Mục 6.4: trường phụ trống thì không hiện (không thêm "—")."""
    _store(_info(**{name: _v(value) for name, value in OPTIONAL.items()}))
    filled = _fragment(client)
    _store(_info())
    empty = _fragment(client)
    assert empty.count(EMPTY) == filled.count(EMPTY)
    assert len(_Dom(empty).text) < len(_Dom(filled).text)


def test_email_source_is_a_numbered_link(client: TestClient) -> None:
    """Mục 6.4: nguồn từ email là link `#email-{id}` với `#n` như trên trang."""
    _store(_info(city=_v("Testville", email_id=30), state=_v("TX", email_id=10)))
    html = _fragment(client)
    for email_id, number in ((20, 3), (30, 1), (10, 2)):
        assert re.search(rf'<a[^>]*href="#email-{email_id}"[^>]*>\s*#{number}\s*</a>', html)
    assert "unverified" not in html
    assert "from document" not in html


def test_unverified_email_value_is_marked(client: TestClient) -> None:
    """Mục 6.4: "unverified" khi `verified` là `False`."""
    _store(_info(city=_v("Testville", verified=False)))
    assert _Dom(_fragment(client)).text.count("unverified") == 1


def test_file_source_shows_filename(client: TestClient) -> None:
    """Mục 6.4: nguồn từ file là tên file kèm "from document"."""
    zip_code = Sourced(value="75999", filename="packing.pdf")
    _store(_info(zip_code=zip_code))
    html = _fragment(client)
    text = _Dom(html).text
    assert "packing.pdf" in text
    assert "from document" in text
    assert "unverified" not in text
    assert "#email-None" not in html


def test_email_data_is_escaped(client: TestClient) -> None:
    """Mục 6.4: giá trị, quote, tên file là dữ liệu từ email: luôn escape."""
    _store(
        _info(
            company=Sourced(value=f"{XSS}-value", email_id=20, quote=f"{XSS}-quote"),
            zip_code=Sourced(value="75999", filename=f"{XSS}-file.pdf", quote=XSS),
            packages=[_line(packaging=_v(f"{XSS}-packaging"))],
            conflicts=[f"{XSS}-conflict"],
            skipped_files=[f"{XSS}-skipped"],
        )
    )
    FakePickup.pending = _request("failed", f"{XSS}-error")
    for html in (_fragment(client), client.get(f"/shipments/{CODE}").text):
        assert XSS not in html
        text = _Dom(html).text
        for suffix in ("value", "file.pdf", "packaging", "conflict", "skipped", "error"):
            assert f"{XSS}-{suffix}" in text


def test_post_requests_and_returns_fragment(client: TestClient) -> None:
    """Mục 6.3: `POST` gọi `request` rồi trả cùng mảnh đó."""
    response = client.post(URL)
    assert response.status_code == 200, response.text
    assert FakePickup.requested == [CODE]
    assert "<html" not in response.text.lower()
    assert _Dom(response.text).body()["attrs"]["data-status"] == "pending"
    assert response.text == _fragment(client)


def test_get_does_not_request(client: TestClient) -> None:
    """Mục 6.3, 6.4: xem mảnh hay trang không tạo yêu cầu."""
    _fragment(client)
    client.get(f"/shipments/{CODE}")
    assert FakePickup.requested == []


@pytest.mark.parametrize("method", ["get", "post"])
def test_unknown_shipment_is_404(client: TestClient, method: str) -> None:
    """Mục 6.3: 404 nếu không có shipment."""
    client.get(URL).raise_for_status()  # route phải tồn tại, không phải 404 vì thiếu route
    response = client.request(method, "/shipments/AE-40404/pickup")
    assert response.status_code == 404
    assert FakePickup.requested == []


def test_page_has_toggle_and_hidden_panel(client: TestClient) -> None:
    """Mục 6.4: nút "Pickup" ở thanh đầu; khung render sẵn ở vùng đọc, mặc định ẩn."""
    dom = _Dom(client.get(f"/shipments/{CODE}").text)
    toggle = dom.by_id("pickup-toggle")
    assert _label(toggle) == "Pickup"
    assert any(_has_class(parent, "topbar") for parent in toggle["parents"])
    body = dom.body()
    assert any(_has_class(parent, "reader") for parent in body["parents"])
    assert any("hidden" in e["attrs"] for e in [body, *body["parents"]])
    assert body["attrs"]["data-status"] == "idle"
    assert "Not extracted yet." in body["text"]


def test_page_renders_saved_result(client: TestClient) -> None:
    """Mục 6.4: nội dung khung là mảnh ở 6.3, render sẵn trong trang."""
    _store(_info())
    FakePickup.pending = _request("running")
    html = client.get(f"/shipments/{CODE}").text
    body = _Dom(html).body()
    assert body["attrs"]["data-status"] == "running"
    for value in ("Testville", "524 lb", "MODEL-MARK", "#3"):
        assert value in body["text"]


def test_signature_value_asks_for_confirmation(client: TestClient) -> None:
    """Mục 6.4: giá trị có `from_signature` thêm "from signature, please confirm"."""
    note = "from signature, please confirm"
    _store(_info())
    assert "from signature" not in _Dom(_fragment(client)).text
    _store(_info(street=_v("9 Office Way", from_signature=True)))
    html = _fragment(client)
    assert _Dom(html).text.count(note) == 1
    assert re.search(r'<a[^>]*href="#email-20"[^>]*>\s*#3\s*</a>', html)


def test_clear_removes_result_and_quote_files(client: TestClient, tmp_path: Path) -> None:
    _store(_info())
    shot = tmp_path / "quote_shots" / CODE / "exfreight-1.png"
    shot.parent.mkdir(parents=True)
    shot.write_bytes(b"png")

    html = client.post(f"{URL}/clear").text

    assert FakePickup.record is None
    assert not shot.exists()
    assert "Not extracted yet." in html

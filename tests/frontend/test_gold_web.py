"""Test web nhãn chuẩn (`classification_eval_spec.md` mục 4) với repository giả.

Giả định về chỗ ghép (spec mục 8: như các route hiện có): `falcon.frontend.app` dùng tên
`ShipmentRepository`, `GoldRepository` và `load_party_directory` ở mức module nên monkeypatch được.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, ClassVar, cast

import pytest
from fastapi.testclient import TestClient

from falcon.backend.shipments.models import EmailView, ShipmentDetail
from falcon.backend.shipments.parties import Channel, PartyDirectory
from falcon.frontend.app import create_app

CODE = "AE-49270"
PARTIES = ["shipper", "agency", "airline", "warehouse", "trucker", "internal"]


class FakePool:
    @contextmanager
    def connection(self) -> Iterator[None]:
        yield None


def _email(id_: int, from_addr: str, to_addr: str = "b@x.com") -> EmailView:
    return EmailView(
        id=id_,
        subject=f"subject {id_}",
        from_addr=from_addr,
        to_addrs=[to_addr],
        cc_addrs=[],
        sent_at=None,
        body_text="Dear Bob, body",
        attachments=[],
    )


class FakeShipments:
    """Shipment AE-49270: email 1 từ x.com (agency), email 2 toàn địa chỉ lạ (unknown)."""

    def __init__(self, conn: object) -> None:
        pass

    def get_shipment_detail(self, code: str) -> ShipmentDetail | None:
        if code.upper() != CODE:
            return None
        return ShipmentDetail(
            code=CODE,
            emails=[
                _email(2, "stranger@unknown.example", "other@unknown.example"),
                _email(1, "a@x.com"),
            ],
        )

    def get_sync_status(self) -> None:
        return None

    def count_unassigned_unread(self) -> int:
        return 0

    def mark_shipment_read(self, code: str) -> bool:
        return code.upper() == CODE


class FakeGold:
    labels: ClassVar[dict[int, Channel]] = {}
    holdout: ClassVar[bool] = False
    calls: ClassVar[list[tuple[str, Any]]] = []

    def __init__(self, conn: object) -> None:
        pass

    def get_labels(self, code: str) -> dict[int, Channel]:
        return dict(FakeGold.labels) if code.upper() == CODE else {}

    def is_holdout(self, code: str) -> bool:
        return FakeGold.holdout

    def set_label(self, email_id: int, party: Channel | None) -> None:
        if email_id not in (1, 2):
            raise LookupError(email_id)
        FakeGold.calls.append(("set_label", (email_id, party)))

    def accept_groups(self, code: str, groups: dict[int, Channel]) -> int:
        if code.upper() != CODE:
            raise LookupError(code)
        FakeGold.calls.append(("accept_groups", dict(groups)))
        return len(groups)

    def set_holdout(self, code: str, holdout: bool) -> None:
        if code.upper() != CODE:
            raise LookupError(code)
        FakeGold.calls.append(("set_holdout", (code.upper(), holdout)))


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> TestClient:
    directory = PartyDirectory(domains={"x.com": Channel.AGENCY})
    monkeypatch.setattr("falcon.frontend.app.ShipmentRepository", FakeShipments)
    monkeypatch.setattr("falcon.frontend.app.GoldRepository", FakeGold)
    monkeypatch.setattr("falcon.frontend.app.load_party_directory", lambda *a, **k: directory)
    FakeGold.labels = {}
    FakeGold.holdout = False
    FakeGold.calls = []
    return TestClient(create_app(cast("Any", FakePool()), tmp_path))


# --- POST /emails/{id}/gold ---


@pytest.mark.parametrize("party", PARTIES)
def test_set_gold_valid_party_returns_204(client: TestClient, party: str) -> None:
    resp = client.post("/emails/1/gold", data={"party": party})
    assert resp.status_code == 204
    assert FakeGold.calls == [("set_label", (1, Channel(party)))]


def test_set_gold_empty_clears_label(client: TestClient) -> None:
    resp = client.post("/emails/1/gold", data={"party": ""})
    assert resp.status_code == 204
    assert FakeGold.calls == [("set_label", (1, None))]


@pytest.mark.parametrize("party", ["unknown", "conflict", "bogus", "AGENCY"])
def test_set_gold_invalid_party_is_422(client: TestClient, party: str) -> None:
    resp = client.post("/emails/1/gold", data={"party": party})
    assert resp.status_code == 422
    assert FakeGold.calls == []


def test_set_gold_missing_email_is_404(client: TestClient) -> None:
    assert client.post("/emails/99/gold", data={"party": "agency"}).status_code == 404


# --- POST /shipments/{code}/gold/accept ---


def test_accept_redirects_and_passes_only_grouped_emails(client: TestClient) -> None:
    resp = client.post(f"/shipments/{CODE}/gold/accept", follow_redirects=False)
    assert resp.status_code == 303
    assert resp.headers["location"] == f"/shipments/{CODE}"
    # Email 2 là unknown nên không được gán.
    assert FakeGold.calls == [("accept_groups", {1: Channel.AGENCY})]


def test_accept_missing_shipment_is_404(client: TestClient) -> None:
    resp = client.post("/shipments/AE-00000/gold/accept", follow_redirects=False)
    assert resp.status_code == 404


# --- POST /shipments/{code}/gold/holdout ---


@pytest.mark.parametrize(("value", "expected"), [("1", True), ("0", False)])
def test_holdout_toggle_redirects(client: TestClient, value: str, expected: bool) -> None:
    resp = client.post(
        f"/shipments/{CODE}/gold/holdout", data={"holdout": value}, follow_redirects=False
    )
    assert resp.status_code == 303
    assert resp.headers["location"] == f"/shipments/{CODE}"
    assert FakeGold.calls == [("set_holdout", (CODE, expected))]


@pytest.mark.parametrize("data", [{"holdout": "2"}, {"holdout": "true"}, {"holdout": ""}, {}])
def test_holdout_invalid_value_is_422(client: TestClient, data: dict[str, str]) -> None:
    resp = client.post(f"/shipments/{CODE}/gold/holdout", data=data, follow_redirects=False)
    assert resp.status_code == 422
    assert FakeGold.calls == []


def test_holdout_missing_shipment_is_404(client: TestClient) -> None:
    resp = client.post(
        "/shipments/AE-00000/gold/holdout", data={"holdout": "1"}, follow_redirects=False
    )
    assert resp.status_code == 404


# --- trang /shipments/{code} ---


def test_detail_shows_controls_and_progress(client: TestClient) -> None:
    FakeGold.labels = {1: Channel.AGENCY}
    text = client.get(f"/shipments/{CODE}").text
    assert "Đã duyệt 1/2" in text
    assert "Đúng hết" in text
    assert "Giữ riêng" in text
    assert "(chưa duyệt)" in text
    for party in PARTIES:
        assert f'value="{party}"' in text
    assert "/gold" in text


def test_detail_tabs_show_reviewed_count_per_group(client: TestClient) -> None:
    FakeGold.labels = {1: Channel.AGENCY, 2: Channel.AGENCY}
    text = client.get(f"/shipments/{CODE}").text
    assert "· bạn 2" in text
    assert "· bạn 0" in text


def test_detail_tabs_hide_reviewed_count_without_labels(client: TestClient) -> None:
    assert "· bạn" not in client.get(f"/shipments/{CODE}").text


def test_detail_no_labels_shows_zero(client: TestClient) -> None:
    text = client.get(f"/shipments/{CODE}").text
    assert "Đã duyệt 0/2" in text
    assert "✓" not in text
    assert "⚠" not in text


def test_detail_label_matching_code_group_is_checked_without_warning(client: TestClient) -> None:
    FakeGold.labels = {1: Channel.AGENCY}
    text = client.get(f"/shipments/{CODE}").text
    assert "✓" in text
    assert "⚠" not in text


def test_detail_label_differing_from_code_group_warns_with_both_groups(
    client: TestClient,
) -> None:
    FakeGold.labels = {1: Channel.AIRLINE}
    text = client.get(f"/shipments/{CODE}").text
    assert "✓" in text
    assert "⚠" in text
    titles = re.findall(r'title="([^"]*)"', text)
    assert any("airline" in t and "agency" in t for t in titles)


def test_detail_holdout_state_reflected(client: TestClient) -> None:
    FakeGold.holdout = True
    on = client.get(f"/shipments/{CODE}").text
    FakeGold.holdout = False
    off = client.get(f"/shipments/{CODE}").text
    assert on != off

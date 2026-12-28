"""Test ba route sửa bảng tra (`parties_edit_spec.md` mục 4) với repository giả.

`PARTIES_FILE` trỏ vào file tạm; `load_party_directory` / `add_party_entry` thật chạy trên file đó.
"""

import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest
from fastapi.testclient import TestClient

from falcon.backend.shipments.models import EmailView, ShipmentDetail
from falcon.backend.shipments.parties import Channel, load_party_directory
from falcon.frontend.app import create_app

CODE = "AE-49270"
PARTIES = ["shipper", "agency", "airline", "warehouse", "trucker", "internal"]
BAYLINK = "ops@baylinkusa.com"
INITIAL = '[agency]\n# khách đã biết\ndomains = ["known.example"]\n'


class FakePool:
    @contextmanager
    def connection(self) -> Iterator[None]:
        yield None


def _email(
    id_: int, to: list[str], cc: list[str] | None = None, from_addr: str = BAYLINK
) -> EmailView:
    return EmailView(
        id=id_,
        subject=f"subject {id_}",
        from_addr=from_addr,
        to_addrs=to,
        cc_addrs=cc or [],
        sent_at=None,
        body_text="Hi all",
        attachments=[],
    )


EMAILS = [
    _email(1, ["dispatch@truck.example"]),  # một khóa lạ (domain)
    _email(2, ["a@one.example"], ["b@two.example"]),  # hai khóa lạ
    _email(3, ["bob@gmail.com"]),  # một khóa lạ (địa chỉ công cộng)
    _email(4, ["a@known.example"]),  # đã biết
    _email(5, ["a@same.example"], ["b@same.example"]),  # hai địa chỉ, một domain
    _email(6, ["x@baylinkusa.com"]),  # toàn Baylink
    _email(7, ["a@corp.example"]),  # một khóa lạ, dùng với nhãn internal
    _email(8, ["a@sub.known.example"]),  # domain con của domain đã biết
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

    def mark_shipment_read(self, code: str) -> bool:
        return code.upper() == CODE


class FakeGold:
    labels: ClassVar[dict[int, Channel]] = {}
    holdout: ClassVar[bool] = False

    def __init__(self, conn: object) -> None:
        pass

    def get_labels(self, code: str) -> dict[int, Channel]:
        return dict(FakeGold.labels) if code.upper() == CODE else {}

    def is_holdout(self, code: str) -> bool:
        return FakeGold.holdout


@pytest.fixture
def parties_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "cfg" / "parties.toml"
    path.parent.mkdir()
    path.write_text(INITIAL, encoding="utf-8")
    monkeypatch.setenv("PARTIES_FILE", str(path))
    return path


class NoAiGroups:
    """`AiGroupRepository` rỗng: pool giả trả conn None (`ai_groups_spec.md` mục 7)."""

    def __init__(self, conn: object) -> None:
        pass

    def get_for_shipment(self, code: str) -> dict[int, Any]:
        return {}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, parties_file: Path) -> TestClient:
    monkeypatch.setattr("falcon.frontend.app.ShipmentRepository", FakeShipments)
    monkeypatch.setattr("falcon.frontend.app.GoldRepository", FakeGold)
    monkeypatch.setattr("falcon.frontend.app.AiGroupRepository", NoAiGroups)
    FakeGold.labels = {}
    FakeGold.holdout = False
    return TestClient(create_app(cast("Any", FakePool()), tmp_path / "data"))


def _auto(client: TestClient, email_id: int, code: str = CODE) -> Any:
    return client.post(f"/shipments/{code}/parties/auto", data={"email_id": email_id})


def _entry(kind: str, value: str, party: str) -> dict[str, str]:
    return {"kind": kind, "value": value, "party": party}


# --- /parties/auto ---


def test_auto_added_single_domain(client: TestClient, parties_file: Path) -> None:
    FakeGold.labels = {1: Channel.TRUCKER}
    resp = _auto(client, 1)
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "added",
        "entries": [_entry("domain", "truck.example", "trucker")],
    }
    assert load_party_directory(parties_file).channel_of("x@truck.example") is Channel.TRUCKER


def test_auto_added_writes_note_with_date_and_code(client: TestClient, parties_file: Path) -> None:
    FakeGold.labels = {1: Channel.TRUCKER}
    _auto(client, 1)
    text = parties_file.read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines() if "truck.example" in ln)
    assert CODE in line
    assert "# 20" in line  # comment ngày YYYY-MM-DD
    assert "# khách đã biết" in text


def test_auto_added_public_address(client: TestClient, parties_file: Path) -> None:
    FakeGold.labels = {3: Channel.SHIPPER}
    resp = _auto(client, 3)
    assert resp.json() == {
        "status": "added",
        "entries": [_entry("address", "bob@gmail.com", "shipper")],
    }
    data = tomllib.loads(parties_file.read_text(encoding="utf-8"))
    assert data["shipper"]["addresses"] == ["bob@gmail.com"]
    assert "gmail.com" not in data["shipper"].get("domains", [])


def test_auto_same_domain_is_added_once(client: TestClient, parties_file: Path) -> None:
    FakeGold.labels = {5: Channel.TRUCKER}
    resp = _auto(client, 5)
    assert resp.json() == {
        "status": "added",
        "entries": [_entry("domain", "same.example", "trucker")],
    }
    assert tomllib.loads(parties_file.read_text(encoding="utf-8"))["trucker"]["domains"] == [
        "same.example"
    ]


def test_auto_uses_stored_label_not_form(client: TestClient) -> None:
    FakeGold.labels = {1: Channel.TRUCKER}
    resp = client.post(f"/shipments/{CODE}/parties/auto", data={"email_id": 1, "party": "airline"})
    assert resp.json()["entries"] == [_entry("domain", "truck.example", "trucker")]


def test_auto_ask_for_two_keys_writes_nothing(client: TestClient, parties_file: Path) -> None:
    FakeGold.labels = {2: Channel.TRUCKER}
    before = parties_file.read_bytes()
    resp = _auto(client, 2)
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ask",
        "entries": [
            _entry("domain", "one.example", "trucker"),
            _entry("domain", "two.example", "trucker"),
        ],
    }
    assert parties_file.read_bytes() == before


def test_auto_internal_always_asks(client: TestClient, parties_file: Path) -> None:
    FakeGold.labels = {7: Channel.INTERNAL}
    before = parties_file.read_bytes()
    resp = _auto(client, 7)
    assert resp.json() == {
        "status": "ask",
        "entries": [_entry("domain", "corp.example", "internal")],
    }
    assert parties_file.read_bytes() == before


def test_auto_blocked_for_holdout_writes_nothing(client: TestClient, parties_file: Path) -> None:
    FakeGold.labels = {1: Channel.TRUCKER}
    FakeGold.holdout = True
    before = parties_file.read_bytes()
    resp = _auto(client, 1)
    assert resp.status_code == 200
    assert resp.json() == {"status": "blocked", "entries": []}
    assert parties_file.read_bytes() == before


@pytest.mark.parametrize("email_id", [4, 6])
def test_auto_none_when_no_unknown_key(
    client: TestClient, parties_file: Path, email_id: int
) -> None:
    FakeGold.labels = {email_id: Channel.AGENCY}
    before = parties_file.read_bytes()
    resp = _auto(client, email_id)
    assert resp.status_code == 200
    assert resp.json() == {"status": "none", "entries": []}
    assert parties_file.read_bytes() == before


def test_auto_second_call_is_none(client: TestClient) -> None:
    FakeGold.labels = {1: Channel.TRUCKER}
    assert _auto(client, 1).json()["status"] == "added"
    assert _auto(client, 1).json() == {"status": "none", "entries": []}


def test_auto_unlabeled_email_is_409(client: TestClient, parties_file: Path) -> None:
    before = parties_file.read_bytes()
    assert _auto(client, 1).status_code == 409
    assert parties_file.read_bytes() == before


def test_auto_missing_shipment_is_404(client: TestClient) -> None:
    assert _auto(client, 1, "AE-00000").status_code == 404


def test_auto_missing_email_is_404(client: TestClient) -> None:
    assert _auto(client, 99).status_code == 404


def test_auto_unwritable_file_is_503_naming_file(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocker = tmp_path / "afile"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("PARTIES_FILE", str(blocker / "parties.toml"))
    FakeGold.labels = {1: Channel.TRUCKER}
    resp = _auto(client, 1)
    assert resp.status_code == 503
    assert "parties.toml" in resp.text


# --- POST /parties (thêm tay) ---


def _add(client: TestClient, email_id: int, address: str, party: str) -> Any:
    return client.post(
        f"/shipments/{CODE}/parties",
        data={"email_id": email_id, "address": address, "party": party},
    )


def test_manual_add_domain(client: TestClient, parties_file: Path) -> None:
    resp = _add(client, 2, "a@one.example", "trucker")
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "added",
        "entries": [_entry("domain", "one.example", "trucker")],
    }
    assert load_party_directory(parties_file).channel_of("z@one.example") is Channel.TRUCKER
    assert load_party_directory(parties_file).channel_of("z@two.example") is None


def test_manual_add_public_address(client: TestClient, parties_file: Path) -> None:
    resp = _add(client, 3, "bob@gmail.com", "agency")
    assert resp.json()["entries"] == [_entry("address", "bob@gmail.com", "agency")]
    assert load_party_directory(parties_file).channel_of("bob@gmail.com") is Channel.AGENCY


@pytest.mark.parametrize("party", PARTIES)
def test_manual_add_accepts_every_party(client: TestClient, party: str) -> None:
    assert _add(client, 7, "a@corp.example", party).status_code == 200


def test_manual_add_normalizes_case(client: TestClient, parties_file: Path) -> None:
    resp = _add(client, 2, " A@One.Example ", "trucker")
    assert resp.status_code == 200
    assert resp.json()["entries"] == [_entry("domain", "one.example", "trucker")]


def test_manual_add_holdout_is_409(client: TestClient, parties_file: Path) -> None:
    FakeGold.holdout = True
    before = parties_file.read_bytes()
    assert _add(client, 2, "a@one.example", "trucker").status_code == 409
    assert parties_file.read_bytes() == before


def test_manual_add_known_domain_is_409(client: TestClient, parties_file: Path) -> None:
    before = parties_file.read_bytes()
    assert _add(client, 4, "a@known.example", "trucker").status_code == 409
    assert parties_file.read_bytes() == before


def test_manual_add_under_known_parent_domain_is_409(client: TestClient) -> None:
    assert _add(client, 8, "a@sub.known.example", "trucker").status_code == 409


def test_manual_add_twice_second_is_409(client: TestClient) -> None:
    assert _add(client, 2, "a@one.example", "trucker").status_code == 200
    assert _add(client, 2, "a@one.example", "agency").status_code == 409


@pytest.mark.parametrize("party", ["bogus", "unknown", "conflict", "AGENCY", ""])
def test_manual_add_invalid_party_is_422(client: TestClient, party: str) -> None:
    assert _add(client, 2, "a@one.example", party).status_code == 422


@pytest.mark.parametrize("address", ["nodomain", "a@b", "a b@one.example", ""])
def test_manual_add_malformed_address_is_422(client: TestClient, address: str) -> None:
    assert _add(client, 2, address, "trucker").status_code == 422


def test_manual_add_address_not_in_email_is_422(client: TestClient, parties_file: Path) -> None:
    before = parties_file.read_bytes()
    assert _add(client, 2, "stranger@other.example", "trucker").status_code == 422
    assert parties_file.read_bytes() == before


def test_manual_add_baylink_domain_is_422(client: TestClient, parties_file: Path) -> None:
    before = parties_file.read_bytes()
    assert _add(client, 1, BAYLINK, "trucker").status_code == 422
    assert parties_file.read_bytes() == before


def test_manual_add_missing_shipment_is_404(client: TestClient) -> None:
    resp = client.post(
        "/shipments/AE-00000/parties",
        data={"email_id": 2, "address": "a@one.example", "party": "trucker"},
    )
    assert resp.status_code == 404


def test_manual_add_missing_email_is_404(client: TestClient) -> None:
    assert _add(client, 99, "a@one.example", "trucker").status_code == 404


def test_manual_add_unwritable_file_is_503(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocker = tmp_path / "afile"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("PARTIES_FILE", str(blocker / "parties.toml"))
    resp = _add(client, 2, "a@one.example", "trucker")
    assert resp.status_code == 503
    assert "parties.toml" in resp.text


# --- POST /parties/undo ---


def _undo(client: TestClient, kind: str, value: str, party: str, code: str = CODE) -> Any:
    return client.post(
        f"/shipments/{code}/parties/undo", data={"kind": kind, "value": value, "party": party}
    )


def test_undo_removes_added_entry(client: TestClient, parties_file: Path) -> None:
    FakeGold.labels = {1: Channel.TRUCKER}
    _auto(client, 1)
    resp = _undo(client, "domain", "truck.example", "trucker")
    assert resp.status_code == 200
    assert resp.json() == {"removed": True}
    assert load_party_directory(parties_file).channel_of("x@truck.example") is None
    assert "# khách đã biết" in parties_file.read_text(encoding="utf-8")
    assert "AE-49270" not in parties_file.read_text(encoding="utf-8")


def test_undo_twice_second_is_false(client: TestClient) -> None:
    FakeGold.labels = {1: Channel.TRUCKER}
    _auto(client, 1)
    assert _undo(client, "domain", "truck.example", "trucker").json() == {"removed": True}
    assert _undo(client, "domain", "truck.example", "trucker").json() == {"removed": False}


def test_undo_wrong_party_does_not_remove(client: TestClient, parties_file: Path) -> None:
    FakeGold.labels = {1: Channel.TRUCKER}
    _auto(client, 1)
    before = parties_file.read_bytes()
    assert _undo(client, "domain", "truck.example", "agency").json() == {"removed": False}
    assert parties_file.read_bytes() == before


def test_undo_wrong_kind_does_not_remove(client: TestClient, parties_file: Path) -> None:
    FakeGold.labels = {1: Channel.TRUCKER}
    _auto(client, 1)
    before = parties_file.read_bytes()
    assert _undo(client, "address", "truck.example", "trucker").json() == {"removed": False}
    assert parties_file.read_bytes() == before


def test_undo_does_not_remove_preexisting_entry_of_other_party(
    client: TestClient, parties_file: Path
) -> None:
    assert _undo(client, "domain", "known.example", "trucker").json() == {"removed": False}
    assert load_party_directory(parties_file).channel_of("a@known.example") is Channel.AGENCY


@pytest.mark.parametrize("kind", ["bogus", "", "Domain"])
def test_undo_invalid_kind_is_422(client: TestClient, kind: str) -> None:
    assert _undo(client, kind, "truck.example", "trucker").status_code == 422


def test_undo_invalid_party_is_422(client: TestClient) -> None:
    assert _undo(client, "domain", "truck.example", "bogus").status_code == 422


def test_undo_missing_shipment_is_404(client: TestClient) -> None:
    assert _undo(client, "domain", "truck.example", "trucker", "AE-00000").status_code == 404

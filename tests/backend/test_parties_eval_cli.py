"""Test lệnh `falcon parties eval` (`classification_eval_spec.md` mục 5, 7) với repository giả.

Giả định về chỗ ghép: `falcon.cli` dùng các tên module `make_dict_connection`, `pending_migrations`,
`GoldRepository`, `ShipmentRepository`, `load_party_directory` (như lệnh `threads` hiện có).
"""

from datetime import UTC, datetime
from typing import Any, ClassVar

import pytest
from typer.testing import CliRunner

from falcon.backend.shipments.gold import GoldShipment
from falcon.backend.shipments.models import EmailView, ShipmentDetail
from falcon.backend.shipments.parties import Channel, PartyDirectory
from falcon.cli import app

SECRET_SUBJECT = "SECRET-SUBJECT-XYZ"
SECRET_BODY = "SECRET-BODY-XYZ"


def _at(hour: int) -> datetime:
    return datetime(2026, 11, 1, hour, 0, tzinfo=UTC)


def _email(id_: int, from_addr: str, hour: int) -> EmailView:
    return EmailView(
        id=id_,
        subject=SECRET_SUBJECT,
        from_addr=from_addr,
        to_addrs=["ops@baylinkusa.com"],
        cc_addrs=[],
        sent_at=_at(hour),
        body_text=SECRET_BODY,
        attachments=[],
    )


X = "a@x.com"  # agency
AIR = "p@air.com"  # airline
STRANGER = "nobody@zzz.example"  # unknown

# Trả theo thứ tự giảm dần như `ShipmentRepository.get_shipment_detail`.
DETAILS = {
    "AE-1": [_email(12, STRANGER, 13), _email(11, AIR, 12), _email(10, X, 11)],
    "AE-2": [_email(21, AIR, 14), _email(12, STRANGER, 13), _email(20, AIR, 11), _email(22, X, 9)],
}
# AE-2: #1 email 22 (chưa nhãn), #2 email 20, #3 email 12, #4 email 21.
LABELS = {
    "AE-1": {10: Channel.AGENCY, 11: Channel.AGENCY, 12: Channel.AIRLINE},
    "AE-2": {20: Channel.AGENCY, 12: Channel.AIRLINE},
}


class FakeConn:
    def __enter__(self) -> FakeConn:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class FakeGold:
    shipments: ClassVar[list[GoldShipment]] = []

    def __init__(self, conn: object) -> None:
        pass

    def list_gold_shipments(self) -> list[GoldShipment]:
        return list(FakeGold.shipments)

    def get_labels(self, code: str) -> dict[int, Channel]:
        return dict(LABELS.get(code.upper(), {}))


class FakeShipments:
    def __init__(self, conn: object) -> None:
        pass

    def get_shipment_detail(self, code: str) -> ShipmentDetail | None:
        emails = DETAILS.get(code.upper())
        return None if emails is None else ShipmentDetail(code=code.upper(), emails=emails)


@pytest.fixture(autouse=True)
def _wire(monkeypatch: pytest.MonkeyPatch) -> None:
    directory = PartyDirectory(domains={"x.com": Channel.AGENCY, "air.com": Channel.AIRLINE})
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setattr("falcon.cli.make_dict_connection", lambda url: FakeConn())
    monkeypatch.setattr("falcon.cli.pending_migrations", lambda conn: [])
    monkeypatch.setattr("falcon.cli.GoldRepository", FakeGold)
    monkeypatch.setattr("falcon.cli.ShipmentRepository", FakeShipments)
    monkeypatch.setattr("falcon.cli.load_party_directory", lambda *a, **k: directory)
    FakeGold.shipments = [
        GoldShipment(code="AE-1", holdout=False, labeled=3, total=3),
        GoldShipment(code="AE-2", holdout=True, labeled=2, total=4),
    ]


def _run(*args: str) -> Any:
    return CliRunner().invoke(app, ["parties", "eval", *args])


def test_eval_all_report() -> None:
    """Mục 5/7: header, độ phủ, độ đúng, email chung chỉ tính một lần (shipment code nhỏ nhất)."""
    result = _run()
    assert result.exit_code == 0, result.output
    out = result.output
    # 4 email: 10, 11, 12 (AE-1) và 20 (AE-2); email 12 ở AE-2 không tính lần hai.
    assert "Bộ nhãn: 2 shipment (dev 1, giữ riêng 1), 4 email có nhãn" in out
    assert "Độ phủ: 3/4 = 75,0%" in out
    assert "unknown 1, conflict 0" in out
    assert "Đúng trên email code đã gán: 1/3 = 33,3%" in out
    assert "Đúng trên tất cả email có nhãn: 1/4 = 25,0%" in out
    assert "Email sai (3)" in out


def test_eval_error_lines_have_code_number_and_email_id() -> None:
    """Mục 5: `mã #n email id: code=.. nhãn=..`; #n tính trên mọi email của shipment từ 1."""
    out = _run().output
    assert "AE-1 #2 email 11: code=airline nhãn=agency" in out
    assert "AE-1 #3 email 12: code=unknown nhãn=airline" in out
    assert "AE-2 #2 email 20: code=airline nhãn=agency" in out
    assert "AE-2 #3 email 12" not in out


def test_eval_does_not_print_subject_body_or_addresses() -> None:
    """Mục 1/5: không in subject, thân thư hay địa chỉ."""
    out = _run().output
    for secret in (SECRET_SUBJECT, SECRET_BODY, X, AIR, STRANGER):
        assert secret not in out


def test_eval_split_dev() -> None:
    """Mục 5: `--split dev` chỉ shipment không giữ riêng."""
    out = _run("--split", "dev").output
    assert "AE-1 #" in out
    assert "AE-2 #" not in out


def test_eval_split_holdout() -> None:
    """Mục 5: `--split holdout` chỉ shipment giữ riêng."""
    out = _run("--split", "holdout").output
    assert "AE-2 #2 email 20" in out
    assert "AE-1 #" not in out


def test_eval_code_ignores_split() -> None:
    """Mục 5: có CODE thì chỉ shipment đó, bỏ qua `--split`; email chung tính trong shipment đó."""
    result = _run("ae-2", "--split", "dev")
    assert result.exit_code == 0, result.output
    assert "AE-2 #2 email 20" in result.output
    assert "AE-2 #3 email 12: code=unknown nhãn=airline" in result.output
    assert "AE-1 #" not in result.output
    assert "Độ phủ: 1/2 = 50,0%" in result.output


def test_eval_no_labels_exits_1() -> None:
    """Mục 5: không có nhãn nào thì in thông báo và thoát mã 1."""
    FakeGold.shipments = []
    result = _run()
    assert result.exit_code == 1
    assert "Chưa có email nào có nhãn." in result.output


def test_eval_split_with_no_match_exits_1() -> None:
    """Mục 5: bộ lọc không khớp nhãn nào thì mã 1."""
    FakeGold.shipments = [GoldShipment(code="AE-1", holdout=False, labeled=3, total=3)]
    result = _run("--split", "holdout")
    assert result.exit_code == 1
    assert "Chưa có email nào có nhãn." in result.output


def test_eval_unknown_code_exits_1() -> None:
    """Mục 5: shipment CODE không có thì thoát mã 1."""
    result = _run("AE-99999")
    assert result.exit_code == 1


def test_eval_invalid_split_rejected() -> None:
    """Mục 5: `--split` chỉ nhận all|dev|holdout."""
    assert _run("--split", "bogus").exit_code != 0

"""Test lệnh `falcon parties input CODE [--email N] [--lookback K]` (spec v3 mục 7.1, 8).

Giả định về chỗ ghép (như `test_parties_eval_cli.py`): `falcon.cli` dùng các tên
`make_dict_connection`,
`pending_migrations`, `ShipmentRepository`, `load_party_directory`.
"""

from datetime import UTC, datetime
from typing import Any, ClassVar

import pytest
from typer.testing import CliRunner

from falcon.agent.cleaning.signature_llm import pending_blocks
from falcon.backend.shipments.models import EmailView, ShipmentDetail, SignatureFields
from falcon.backend.shipments.parties import Channel, PartyDirectory
from falcon.cli import app

KNOWN = "ann@known.example"
STRANGER_A = "who1@strange-a.example"
STRANGER_B = "who2@strange-b.example"
OPS = "ops@baylinkusa.com"


def at(day: int) -> datetime:
    return datetime(2026, 11, day, 9, tzinfo=UTC)


def mail(
    email_id: int, *, sender: str, to: list[str], subject: str, body: str, sent_at: datetime
) -> EmailView:
    return EmailView(
        id=email_id,
        subject=subject,
        from_addr=sender,
        to_addrs=to,
        cc_addrs=[],
        sent_at=sent_at,
        body_text=body,
        attachments=[],
        message_id=f"<m{email_id}@x>",
    )


_EXTRA: dict[str, list[EmailView]] = {}


def _details() -> dict[str, list[EmailView]]:
    emails = [
        mail(10, sender=OPS, to=[KNOWN], subject="SUBJ-ONE", body="BODY-ONE", sent_at=at(1)),
        mail(11, sender=OPS, to=[STRANGER_A], subject="SUBJ-TWO", body="BODY-TWO", sent_at=at(2)),
        mail(12, sender=OPS, to=[KNOWN], subject="SUBJ-THREE", body="BODY-THREE", sent_at=at(3)),
        mail(13, sender=OPS, to=[STRANGER_B], subject="SUBJ-FOUR", body="BODY-FOUR", sent_at=at(4)),
    ]
    return {"AE-1": list(reversed(emails)), **_EXTRA}  # repo trả giảm dần


class FakeConn:
    def __enter__(self) -> FakeConn:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class FakeShipments:
    def __init__(self, conn: object) -> None:
        pass

    def get_shipment_detail(self, code: str) -> ShipmentDetail | None:
        emails = _details().get(code.upper())
        return None if emails is None else ShipmentDetail(code=code.upper(), emails=emails)


class FakeSignatures:
    stored: ClassVar[dict[str, SignatureFields]] = {}

    def __init__(self, conn: object) -> None:
        pass

    def get(self, keys: object) -> dict[str, SignatureFields]:
        return dict(FakeSignatures.stored)

    def all_keys(self) -> set[str]:
        return set(FakeSignatures.stored)


@pytest.fixture(autouse=True)
def _wire(monkeypatch: pytest.MonkeyPatch) -> None:
    directory = PartyDirectory(domains={"known.example": Channel.AGENCY})
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("falcon.cli.make_dict_connection", lambda url: FakeConn())
    monkeypatch.setattr("falcon.cli.pending_migrations", lambda conn: [])
    monkeypatch.setattr("falcon.cli.ShipmentRepository", FakeShipments)
    monkeypatch.setattr("falcon.cli.load_party_directory", lambda *a, **k: directory)
    monkeypatch.setattr("falcon.cli.SignatureRepository", FakeSignatures, raising=False)
    FakeSignatures.stored = {}


def _run(*args: str) -> Any:
    return CliRunner().invoke(app, ["parties", "input", *args])


def test_input_specific_email_prints_block_with_current_role() -> None:
    """Mục 7.1: `--email N` in prompt của email #N, role current, đúng khuôn mục 3."""
    result = _run("AE-1", "--email", "2")
    assert result.exit_code == 0, result.output
    out = result.output
    assert 'role="current"' in out
    assert 'n="2"' in out
    assert "SUBJ-TWO" in out
    assert "BODY-TWO" in out
    assert "[unknown]" in out
    assert "SUBJ-ONE" not in out  # lookback mặc định 0


def test_input_default_is_unknown_or_conflict_emails_only() -> None:
    """Mục 7.1: mặc định mọi email code gán unknown/conflict (#2 và #4), không in email ok."""
    result = _run("AE-1")
    assert result.exit_code == 0, result.output
    out = result.output
    assert "SUBJ-TWO" in out and "SUBJ-FOUR" in out
    assert "SUBJ-ONE" not in out and "SUBJ-THREE" not in out


def test_input_lookback_adds_previous_blocks() -> None:
    """Mục 7.1: `--lookback K` thêm K email lùi, gần nhất trước."""
    result = _run("AE-1", "--email", "4", "--lookback", "2")
    assert result.exit_code == 0, result.output
    out = result.output
    assert 'role="previous-1"' in out and 'role="previous-2"' in out
    assert 'role="previous-3"' not in out
    assert out.index("SUBJ-THREE") < out.index("SUBJ-TWO")
    assert "SUBJ-ONE" not in out


def test_input_lookback_stops_at_available_emails() -> None:
    """Mục 7.1/4: hết email trước thì dừng, không lỗi."""
    result = _run("AE-1", "--email", "2", "--lookback", "3")
    assert result.exit_code == 0, result.output
    assert 'role="previous-1"' in result.output
    assert 'role="previous-2"' not in result.output


def test_input_missing_email_number_is_clear_error() -> None:
    """Mục 8: --email không tồn tại -> lỗi rõ, không in khối email."""
    result = _run("AE-1", "--email", "99")
    assert result.exit_code != 0
    assert "<email" not in result.output
    assert "BODY-" not in result.output
    assert "99" in result.output


def test_input_unknown_shipment_is_error() -> None:
    """Mục 7.1: shipment không có -> thoát khác 0."""
    result = _run("AE-99999")
    assert result.exit_code != 0
    assert "<email" not in result.output


def test_input_does_not_call_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mục 7.1/8: không gọi model, không cần khóa Claude."""

    async def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("model được gọi")

    monkeypatch.setattr(
        "falcon.agent.classification.email_classifier.classify_email", forbidden, raising=False
    )
    monkeypatch.setattr("falcon.agent.classification.classifier.query", forbidden, raising=False)
    result = _run("AE-1", "--email", "2", "--lookback", "1")
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize("stored", [True, False])
def test_input_reads_stored_signatures_without_model(
    monkeypatch: pytest.MonkeyPatch, stored: bool
) -> None:
    """`cleaning_spec.md` mục 9: đọc `email_signatures`; không gọi model để rút thêm."""
    body = "Cargo ready.\n\nRegards,\nPat\nZeta Freight LLC\nTel: 555-010-2233"
    email = mail(20, sender=STRANGER_A, to=[OPS], subject="SUBJ", body=body, sent_at=at(1))
    monkeypatch.setitem(_EXTRA, "AE-5", [email])
    if stored:
        ((key, _),) = pending_blocks([email], set())
        FakeSignatures.stored = {key: SignatureFields(company="Zeta Freight LLC")}
    calls: list[str] = []

    async def extract(block: str, model: str) -> SignatureFields:
        calls.append(block)
        return SignatureFields()

    monkeypatch.setattr("falcon.cli.extract_with_claude", extract, raising=False)
    monkeypatch.setattr("falcon.agent.cleaning.signature_llm.extract_with_claude", extract)
    result = _run("AE-5", "--email", "1")
    assert result.exit_code == 0, result.output
    assert (f"Email: {STRANGER_A}\nZeta Freight LLC" in result.output) is stored
    assert ("Regards," in result.output) is not stored
    assert calls == []

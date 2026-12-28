"""Test `falcon web` truyền `cleaned_texts` cho `create_app` (`cleaning_spec.md` mục 10).

Giả định về chỗ ghép (như các test CLI khác): `falcon.cli` dùng các tên `SyncConfig`,
`make_dict_connection`, `pending_migrations`, `ConnectionPool`, `create_app`, `uvicorn`,
`load_party_directory`, `SignatureRepository`.
"""

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from typer.testing import CliRunner

from falcon.agent.classification.email_input import build_email_blocks
from falcon.agent.cleaning.signature_llm import pending_blocks
from falcon.backend.shipments.models import EmailView, SignatureFields
from falcon.backend.shipments.parties import Channel, PartyDirectory
from falcon.cli import app

DIRECTORY = PartyDirectory(domains={"known.example": Channel.AGENCY})
BLOCK = "Best Regards,\nAnn Example\nEXAMPLE CARGO INC.\nTel: 1-555-010-0199"


class FakeConn:
    def __enter__(self) -> FakeConn:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class FakePool:
    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    def __enter__(self) -> FakePool:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class FakeSignatures:
    stored: ClassVar[dict[str, SignatureFields]] = {}

    def __init__(self, conn: object) -> None:
        pass

    def get(self, keys: object) -> dict[str, SignatureFields]:
        return dict(FakeSignatures.stored)

    def all_keys(self) -> set[str]:
        return set(FakeSignatures.stored)

    def save(self, *args: object) -> None:
        raise AssertionError("falcon web chỉ đọc chữ ký")


def _mail(email_id: int, body: str) -> EmailView:
    return EmailView(
        id=email_id,
        subject=f"subject {email_id}",
        from_addr="ann@known.example",
        to_addrs=["ops@baylinkusa.com"],
        cc_addrs=[],
        sent_at=datetime(2026, 11, email_id, 9, tzinfo=UTC),
        body_text=body,
        attachments=[],
    )


def _no_model(*args: object, **kwargs: object) -> None:
    raise AssertionError("falcon web không được gọi model")


def test_web_passes_cleaned_texts_from_stored_signatures_mục_10(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Mục 10: dùng `build_email_blocks` với bảng tra và chữ ký đã lưu; không gọi model."""
    captured: dict[str, Any] = {}

    def fake_create_app(*args: Any, **kwargs: Any) -> object:
        captured["cleaned_texts"] = kwargs.get("cleaned_texts", args[3] if len(args) > 3 else None)
        return object()

    config = SimpleNamespace(data_dir=tmp_path, interval_seconds=300)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setattr("falcon.cli.SyncConfig", SimpleNamespace(from_env=lambda: config))
    monkeypatch.setattr("falcon.cli.make_dict_connection", lambda url: FakeConn())
    monkeypatch.setattr("falcon.cli.pending_migrations", lambda conn: [])
    monkeypatch.setattr("falcon.cli.ConnectionPool", FakePool)
    monkeypatch.setattr("falcon.cli.create_app", fake_create_app, raising=False)
    monkeypatch.setattr("falcon.frontend.app.create_app", fake_create_app)
    monkeypatch.setattr("falcon.cli.uvicorn.run", lambda *a, **k: None)
    monkeypatch.setattr("falcon.cli.load_party_directory", lambda *a, **k: DIRECTORY)
    monkeypatch.setattr("falcon.cli.SignatureRepository", FakeSignatures)
    monkeypatch.setattr("falcon.cli.extract_with_claude", _no_model)
    monkeypatch.setattr("falcon.cli.resolve_signatures", _no_model)

    emails = [_mail(2, f"Cargo is ready.\n\n{BLOCK}"), _mail(1, "Hello there.")]
    pending = pending_blocks(emails, set())
    assert len(pending) == 1
    key = pending[0][0]
    FakeSignatures.stored = {key: SignatureFields(name="Ann Example", company="EXAMPLE CARGO INC.")}

    result = CliRunner().invoke(app, ["web"])

    assert result.exit_code == 0, result.output
    cleaned: Callable[[Any, list[EmailView]], Mapping[int, str]] | None
    cleaned = captured["cleaned_texts"]
    assert cleaned is not None
    expected = build_email_blocks(emails, DIRECTORY, signatures=FakeSignatures.stored)
    assert dict(cleaned(FakeConn(), emails)) == {i: block.text for i, block in expected.items()}
    assert "EXAMPLE CARGO INC." in expected[2].text
    assert "1-555-010-0199" not in expected[2].text  # đã thay khối bằng chữ ký rút gọn

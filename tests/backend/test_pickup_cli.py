"""Lệnh `falcon pickup extract` (`pickup_extraction_spec.md` mục 5.3) với chỗ ghép giả.

Theo quy ước các test CLI khác, `falcon.cli` dùng các tên `make_dict_connection`,
`pending_migrations`, `load_party_directory`, `ShipmentRepository`, `GoldRepository`,
`AiGroupRepository`, `SignatureRepository`, `PickupRepository`, `extract_pickup`.
`extract_pickup` thật vẫn chạy, chỉ thay `CallFn` bằng bản giả: không gọi model.
"""

from collections.abc import Collection, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from falcon.agent.extraction.pickup import Document, PickupInput, extract_pickup
from falcon.backend.shipments.models import AttachmentInfo, EmailView, ShipmentDetail
from falcon.backend.shipments.parties import Channel, PartyDirectory
from falcon.backend.shipments.pickup import DocumentCandidate, PickupInfo
from falcon.cli import app

OPS = "ops@baylinkusa.com"
SHIPPER = "pat@acme-widgets.example"
DIRECTORY = PartyDirectory(domains={"acme-widgets.example": Channel.SHIPPER})
SHA = "ab" * 32
BODY = "2 pallets 48x40x50, 500 each. 120 Sample Harbor Rd, Testville TX"
SENT = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


def _r(value: str, quote: str | None = None) -> dict[str, object]:
    return {"value": value, "email": 1, "file": None, "quote": quote or value}


def _body_reply() -> dict[str, object]:
    """Thiếu `zip_code` để có lượt 2."""
    return {
        "packages": [
            {
                "quantity": _r("2", "2 pallets"),
                "length": _r("48"),
                "width": _r("40"),
                "height": _r("50"),
                "weight_each": _r("500"),
            }
        ],
        "street": _r("120 Sample Harbor Rd"),
        "city": _r("Testville"),
        "state": _r("TX"),
        "conflicts": ["CONFLICT-MARK"],
    }


def _doc_reply() -> dict[str, object]:
    return {"zip_code": {"value": "75999", "email": None, "file": "packing.pdf", "quote": ""}}


class FakeConn:
    def __enter__(self) -> FakeConn:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class Env:
    def __init__(self) -> None:
        self.responses: list[dict[str, object] | Exception] = [_body_reply(), _doc_reply()]
        self.calls: list[tuple[list[Document], str]] = []
        self.saved: list[dict[str, Any]] = []
        self.candidates = [
            self.candidate("packing.pdf", SHA, "application/pdf"),
            self.candidate("notes.docx", "cd" * 32, "application/msword"),
        ]
        self.emails = [
            EmailView(
                id=7,
                subject="AE-10001 pickup",
                from_addr=SHIPPER,
                to_addrs=[OPS],
                cc_addrs=[],
                sent_at=SENT,
                body_text=BODY,
                attachments=[
                    AttachmentInfo(
                        id=1, filename="packing.pdf", content_type="application/pdf", size_bytes=9
                    )
                ],
            )
        ]

    @staticmethod
    def candidate(filename: str, sha: str, content_type: str) -> DocumentCandidate:
        return DocumentCandidate(
            email_id=7,
            filename=filename,
            content_type=content_type,
            size_bytes=9,
            sha256=sha,
            sent_at=SENT,
        )

    async def call(
        self, system: str, prompt: str, documents: Sequence[Document], model: str
    ) -> dict[str, object]:
        self.calls.append((list(documents), model))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    state = Env()
    files = tmp_path / "data" / "attachments"
    files.mkdir(parents=True)
    (files / SHA).write_bytes(b"%PDF-fake")

    class FakeShipments:
        def __init__(self, conn: object) -> None:
            pass

        def get_shipment_detail(self, code: str) -> ShipmentDetail | None:
            if code.upper() != "AE-10001":
                return None
            return ShipmentDetail(code="AE-10001", emails=state.emails)

    class FakeGold:
        def __init__(self, conn: object) -> None:
            pass

        def get_labels(self, code: str) -> dict[int, Channel]:
            return {}

    class FakeAi:
        def __init__(self, conn: object) -> None:
            pass

        def get_for_shipment(self, code: str) -> dict[int, object]:
            return {}

        def get_many(self, email_ids: Collection[int]) -> dict[int, object]:
            return {}

    class FakeSignatures:
        def __init__(self, conn: object) -> None:
            pass

        def get(self, keys: Collection[str]) -> dict[str, object]:
            return {}

        def all_keys(self) -> set[str]:
            return set()

    class FakePickup:
        def __init__(self, conn: object) -> None:
            pass

        def attachments_for(self, email_ids: Collection[int]) -> list[DocumentCandidate]:
            return [c for c in state.candidates if c.email_id in email_ids]

        def save_result(
            self,
            code: str,
            info: PickupInfo,
            *,
            model: str,
            prompt_version: str,
            guide_version: str,
        ) -> None:
            state.saved.append(
                {"code": code, "info": info, "model": model, "prompt_version": prompt_version}
            )

        def get(self, code: str) -> None:
            return None

    async def fake_extract(
        data: PickupInput, model: str = "opus", call: object = None
    ) -> PickupInfo:
        return await extract_pickup(data, model, call=state.call)

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PARTIES_FILE", str(tmp_path / "parties.toml"))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "fake-token")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("falcon.cli.make_dict_connection", lambda url: FakeConn())
    monkeypatch.setattr("falcon.cli.pending_migrations", lambda conn: [])
    monkeypatch.setattr("falcon.cli.load_party_directory", lambda *a, **k: DIRECTORY)
    monkeypatch.setattr("falcon.cli.ShipmentRepository", FakeShipments)
    monkeypatch.setattr("falcon.cli.GoldRepository", FakeGold)
    monkeypatch.setattr("falcon.cli.AiGroupRepository", FakeAi)
    monkeypatch.setattr("falcon.cli.SignatureRepository", FakeSignatures)
    # Không `raising=False`: thiếu tên thì phải hỏng ngay, không được gọi model thật.
    monkeypatch.setattr("falcon.cli.PickupRepository", FakePickup)
    monkeypatch.setattr("falcon.cli.extract_pickup", fake_extract)
    return state


def run(*args: str) -> Any:
    return CliRunner().invoke(app, ["pickup", "extract", *args])


def test_extract_prints_sources_and_saves(env: Env) -> None:
    """Mục 5.3: từng trường kèm `#n` hoặc tên file, thiếu, mâu thuẫn, file bỏ qua; lưu DB."""
    result = run("AE-10001")
    assert result.exit_code == 0, result.output
    for expected in ("Testville", "75999", "#1", "packing.pdf", "CONFLICT-MARK", "notes.docx"):
        assert expected in result.output
    (saved,) = env.saved
    assert saved["code"].upper() == "AE-10001"
    assert saved["model"] == "opus"
    assert saved["prompt_version"]
    assert saved["info"].zip_code.filename == "packing.pdf"
    assert saved["info"].city.email_id == 7
    assert saved["info"].skipped_files == ["notes.docx"]
    assert env.calls[0] == ([], "opus")
    assert env.calls[1][0] == [Document(filename="packing.pdf", data=b"%PDF-fake")]


def test_extract_model_option(env: Env) -> None:
    """Mục 5.3: `--model`."""
    result = run("AE-10001", "--model", "opus-x")
    assert result.exit_code == 0, result.output
    assert [model for _, model in env.calls] == ["opus-x", "opus-x"]
    assert env.saved[0]["model"] == "opus-x"


def test_extract_prints_missing_fields(env: Env) -> None:
    """Mục 5.3: in danh sách thiếu."""
    env.candidates = []
    env.responses = [_body_reply()]
    result = run("AE-10001")
    assert result.exit_code == 0, result.output
    assert "zip_code" in result.output
    assert env.saved[0]["info"].missing == ["zip_code"]


def test_extract_marks_unverified_values(env: Env) -> None:
    """Mục 5.3: đánh dấu chưa đối chiếu (đầu ra khác khi quote không khớp)."""
    env.candidates = []
    verified = _body_reply()
    unverified = _body_reply()
    unverified["city"] = _r("Testville", "quote that is not there")
    env.responses = [verified, unverified]
    first = run("AE-10001")
    second = run("AE-10001")
    assert (first.exit_code, second.exit_code) == (0, 0), second.output
    assert first.stdout != second.stdout


def test_extract_unknown_shipment(env: Env) -> None:
    """Mục 5.3: không có shipment thì thoát mã 1, không gọi model."""
    result = run("AE-40404")
    assert result.exit_code == 1
    assert "AE-40404" in result.output
    assert (env.calls, env.saved) == ([], [])


def test_extract_without_inbound_shipper_email(env: Env) -> None:
    """Mục 2, 5.3: báo "chưa có email nhóm shipper", thoát mã 1, không gọi model."""
    env.emails = [env.emails[0].model_copy(update={"from_addr": OPS, "to_addrs": [SHIPPER]})]
    result = run("AE-10001")
    assert result.exit_code == 1
    assert "shipper" in result.output
    assert (env.calls, env.saved) == ([], [])


def test_extract_first_pass_failure_saves_nothing(env: Env) -> None:
    """Mục 4: một lượt gọi lỗi thì không lưu kết quả dở."""
    env.responses = [RuntimeError("boom")]
    result = run("AE-10001")
    assert result.exit_code == 1
    assert env.saved == []


def test_extract_second_pass_failure_saves_first_result(env: Env) -> None:
    """Mục 4: lượt 2 lỗi thì lưu kết quả lượt 1 kèm lý do."""
    env.responses = [_body_reply(), RuntimeError("boom")]
    result = run("AE-10001")
    assert result.exit_code == 0, result.output
    info = env.saved[0]["info"]
    assert info.city.value == "Testville"
    assert info.zip_code is None
    assert any(line.startswith("documents:") for line in info.conflicts)

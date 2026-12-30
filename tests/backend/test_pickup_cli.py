"""Lệnh `falcon pickup extract|run` (`pickup_extraction_spec.md` mục 5.3, 6.2), chỗ ghép giả.

Theo quy ước các test CLI khác, `falcon.cli` dùng các tên `make_dict_connection`,
`pending_migrations`, `load_party_directory`, `ShipmentRepository`, `GoldRepository`,
`AiGroupRepository`, `SignatureRepository`, `PickupRepository`, `extract_pickup`.
`extract_pickup` thật vẫn chạy, chỉ thay `CallFn` bằng bản giả: không gọi model.
"""

import asyncio
import re
from collections.abc import Collection, Sequence
from datetime import UTC, datetime, timedelta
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
        self.codes = {"AE-10001"}
        self.broken: dict[str, Exception] = {}
        self.queue: list[str] = []
        self.finished: list[str] = []
        self.failed: list[tuple[str, str]] = []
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
            if code.upper() in state.broken:
                raise state.broken[code.upper()]
            if code.upper() not in state.codes:
                return None
            return ShipmentDetail(code=code.upper(), emails=state.emails)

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

        def claim_next(self, stale_after: timedelta = timedelta(minutes=10)) -> str | None:
            return state.queue.pop(0) if state.queue else None

        def finish(self, code: str) -> None:
            state.finished.append(code)

        def fail(self, code: str, error: str) -> None:
            state.failed.append((code, error))

    async def fake_extract(
        data: PickupInput, model: str | None = None, call: object = None
    ) -> PickupInfo:
        # Ép một model để số lượt gọi giả cố định; định tuyến đã có test ở tests/agent.
        return await extract_pickup(data, model or "sonnet", call=state.call)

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
    assert saved["model"] == "sonnet"
    assert saved["prompt_version"]
    assert saved["info"].zip_code.filename == "packing.pdf"
    assert saved["info"].city.email_id == 7
    assert saved["info"].skipped_files == ["notes.docx"]
    assert env.calls[0] == ([], "sonnet")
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


# `falcon pickup run` (mục 6.2)

NO_EMAIL = "Chưa có email nhóm shipper gửi đến."


class StopLoop(BaseException):
    """Thoát vòng `--loop` trong test."""


def run_queue(*args: str) -> Any:
    return CliRunner().invoke(app, ["pickup", "run", *args])


@pytest.fixture
def queued(env: Env) -> Env:
    """Hai yêu cầu đang chờ; không có PDF nên mỗi shipment một lượt gọi."""
    env.codes = {"AE-10001", "AE-10002"}
    env.candidates = []
    env.queue = ["AE-10001", "AE-10002"]
    env.responses = [_body_reply(), _body_reply()]
    return env


def test_run_processes_all_requests_then_exits(queued: Env) -> None:
    """Mục 6.2: không `--loop` thì xử lý hết rồi thoát mã 0; xong thì lưu và `finish`."""
    result = run_queue()
    assert result.exit_code == 0, result.output
    assert [s["code"] for s in queued.saved] == ["AE-10001", "AE-10002"]
    assert [s["model"] for s in queued.saved] == ["sonnet", "sonnet"]
    assert all(s["prompt_version"] for s in queued.saved)
    assert queued.finished == ["AE-10001", "AE-10002"]
    assert (queued.failed, queued.queue) == ([], [])


def test_run_without_requests(env: Env) -> None:
    """Mục 6.2: không có việc thì thoát mã 0, không gọi model."""
    result = run_queue()
    assert result.exit_code == 0, result.output
    assert (env.calls, env.saved, env.finished, env.failed) == ([], [], [], [])


def test_run_model_option(queued: Env) -> None:
    """Mục 6.2: `--model`."""
    result = run_queue("--model", "opus-x")
    assert result.exit_code == 0, result.output
    assert [model for _, model in queued.calls] == ["opus-x", "opus-x"]
    assert [s["model"] for s in queued.saved] == ["opus-x", "opus-x"]


def test_run_reads_documents_like_extract(env: Env) -> None:
    """Mục 6.2: mỗi yêu cầu làm như `pickup extract` (đọc PDF khi thiếu trường)."""
    env.queue = ["AE-10001"]
    result = run_queue()
    assert result.exit_code == 0, result.output
    assert env.calls[1][0] == [Document(filename="packing.pdf", data=b"%PDF-fake")]
    assert env.saved[0]["info"].zip_code.filename == "packing.pdf"
    assert env.finished == ["AE-10001"]


def test_run_without_inbound_shipper_email_fails_request(queued: Env) -> None:
    """Mục 6.2: `fail` với đúng thông báo, không gọi model."""
    queued.queue = ["AE-10001"]
    queued.emails = [queued.emails[0].model_copy(update={"from_addr": OPS, "to_addrs": [SHIPPER]})]
    result = run_queue()
    assert result.exit_code == 0, result.output
    assert queued.failed == [("AE-10001", NO_EMAIL)]
    assert (queued.calls, queued.saved, queued.finished) == ([], [], [])


def test_run_model_error_fails_request_and_continues(queued: Env) -> None:
    """Mục 6.2: `RuntimeError` của `extract_pickup` thì `fail` với thông báo đó; giữ kết quả cũ."""
    queued.responses = [ValueError("SECRET-BODY"), _body_reply()]
    result = run_queue()
    assert result.exit_code == 0, result.output
    assert queued.failed == [("AE-10001", "Could not extract AE-10001: ValueError")]
    assert [s["code"] for s in queued.saved] == ["AE-10002"]
    assert queued.finished == ["AE-10002"]


@pytest.mark.parametrize("error", [ValueError("SECRET-DETAIL"), OSError("SECRET-DETAIL")])
def test_run_other_error_records_only_type(
    queued: Env, caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    """Mục 6.2: lỗi riêng một shipment thì `fail` bằng tên loại lỗi, làm tiếp yêu cầu sau."""
    queued.broken = {"AE-10001": error}
    queued.responses = [_body_reply()]
    result = run_queue()
    assert result.exit_code == 0, result.output
    ((code, message),) = queued.failed
    assert code == "AE-10001"
    assert type(error).__name__ in message
    assert "SECRET" not in message
    assert "SECRET" not in result.output + caplog.text
    assert [s["code"] for s in queued.saved] == ["AE-10002"]
    assert queued.finished == ["AE-10002"]


def test_run_missing_token(queued: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mục 6.2: thiếu `CLAUDE_CODE_OAUTH_TOKEN` thì báo và thoát mã 1."""
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN")
    result = run_queue()
    assert result.exit_code == 1
    assert "CLAUDE_CODE_OAUTH_TOKEN" in result.output
    assert queued.queue == ["AE-10001", "AE-10002"]
    assert queued.calls == []


def test_run_missing_table(queued: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mục 6.2: thiếu bảng thì báo và thoát mã 1."""
    monkeypatch.setattr("falcon.cli.pending_migrations", lambda conn: [15])
    result = run_queue()
    assert result.exit_code == 1
    assert "migrate" in result.output
    assert queued.queue == ["AE-10001", "AE-10002"]
    assert queued.calls == []


def test_run_loop_waits_5_seconds_when_idle(queued: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mục 6, 6.2: `--loop` làm hết việc rồi mới chờ 5 giây, sau đó hỏi lại."""
    delays: list[float] = []
    finished_at_sleep: list[int] = []
    real_sleep = asyncio.sleep
    queued.codes.add("AE-10003")
    queued.responses.append(_body_reply())

    def record(seconds: float) -> None:
        delays.append(seconds)
        finished_at_sleep.append(len(queued.finished))
        if len(delays) == 1:
            queued.queue.append("AE-10003")
        else:
            raise StopLoop

    async def fake_async_sleep(seconds: float, result: Any = None) -> Any:
        if seconds >= 1:
            record(seconds)
            seconds = 0
        return await real_sleep(seconds, result)

    monkeypatch.setattr("time.sleep", record)
    monkeypatch.setattr("asyncio.sleep", fake_async_sleep)
    with pytest.raises(StopLoop):
        CliRunner().invoke(app, ["pickup", "run", "--loop"], catch_exceptions=False)
    assert delays == [5, 5]
    assert finished_at_sleep == [2, 3]


def test_compose_has_extract_service() -> None:
    """Mục 6.2: service `extract` chạy `pickup run --loop`, cấu hình như `classify`."""
    compose = (Path(__file__).parents[2] / "docker-compose.yml").read_text(encoding="utf-8")
    match = re.search(r"^  extract:\n((?:(?:    .*)?\n)+)", compose, re.MULTILINE)
    assert match is not None, "thiếu service extract"
    block = match.group(1)
    command = re.search(r"command:(.*)", block)
    assert command is not None
    assert re.findall(r"[\w-]+", command.group(1))[:3] == ["pickup", "run", "--loop"]
    for setting in (
        "<<: *app",
        "restart: unless-stopped",
        "user:",
        "DATABASE_URL:",
        "DATA_DIR:",
        "CLAUDE_CONFIG_DIR:",
    ):
        assert setting in block

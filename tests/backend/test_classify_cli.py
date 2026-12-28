"""Lệnh `falcon classify run|report` (`ai_groups_spec.md` mục 8) với chỗ ghép giả.

`falcon.cli` dùng các tên `make_dict_connection`, `pending_migrations`, `AiGroupRepository`,
`pending_jobs`, `run_jobs`, `load_party_directory`.
"""

import asyncio
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

import pytest
from typer.testing import CliRunner

from falcon.agent.classification.ai_groups import Job, RunSummary
from falcon.backend.shipments.ai_groups import AiGroup
from falcon.backend.shipments.models import EmailView
from falcon.backend.shipments.parties import Channel, PartyDirectory
from falcon.cli import app

RUBRIC = """\
---
version: v001
parent: null
created: 2026-12-24T03:10:00Z
model: opus
dev_shipments: 2
dev_emails: 5
---
# Rubric phân loại email

## Luật
### R1 [shipper] Pick up request
Dấu hiệu: ready for pickup
"""


class StopLoop(BaseException):
    """Thoát vòng `--loop` trong test."""


class FakeConn:
    def __enter__(self) -> FakeConn:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class FakeAi:
    saved: ClassVar[list[AiGroup]] = []
    labeled: ClassVar[list[tuple[AiGroup, Channel]]] = []

    def __init__(self, conn: object) -> None:
        pass

    def save(self, group: AiGroup) -> None:
        FakeAi.saved.append(group)

    def list_labeled(self) -> list[tuple[AiGroup, Channel]]:
        return list(FakeAi.labeled)


def _group(email_id: int = 1) -> AiGroup:
    return AiGroup.model_validate(
        {
            "email_id": email_id,
            "status": "classified",
            "party": "agency",
            "confidence": "high",
            "reason": "SECRET-REASON",
            "evidence": "SECRET-EVIDENCE",
            "rules": [],
            "model": "haiku",
            "prompt_version": "v3.0",
            "rubric_version": "v001",
        }
    )


class Env:
    def __init__(self) -> None:
        self.pending: list[dict[str, Any]] = []
        self.runs: list[dict[str, Any]] = []
        email = EmailView(
            id=1,
            subject="SECRET-SUBJECT",
            from_addr="pat@nowhere.example",
            to_addrs=["ops@baylinkusa.com"],
            cc_addrs=[],
            sent_at=datetime(2026, 11, 1, tzinfo=UTC),
            body_text="SECRET-BODY",
            attachments=[],
        )
        self.jobs = [Job("AE-1", 1, [email])]

    def pending_jobs(
        self, conn: object, directory: object, *, now: datetime, days: int, limit: int
    ) -> list[Job]:
        assert now.tzinfo is not None
        self.pending.append({"days": days, "limit": limit})
        return list(self.jobs)

    async def run_jobs(
        self,
        jobs: list[Job],
        directory: object,
        *,
        model: str,
        rubric: Any,
        classify_fn: object,
        save: Callable[[AiGroup], None],
        parallel: int = 4,
    ) -> RunSummary:
        self.runs.append({"jobs": list(jobs), "model": model, "rubric": rubric})
        for job in jobs:
            save(_group(job.email_id))
        return RunSummary(classified=len(jobs), uncertain=0, error=0, aborted=False)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Env:
    state = Env()
    folder = tmp_path / "data" / "rubrics" / "classification"
    folder.mkdir(parents=True)
    (folder / "v001.md").write_text(RUBRIC, encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@localhost/db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PARTIES_FILE", str(tmp_path / "parties.toml"))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "fake-token")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("falcon.cli.make_dict_connection", lambda url: FakeConn())
    monkeypatch.setattr("falcon.cli.pending_migrations", lambda conn: [])
    monkeypatch.setattr("falcon.cli.load_party_directory", lambda *a, **k: PartyDirectory())
    monkeypatch.setattr("falcon.cli.AiGroupRepository", FakeAi, raising=False)
    monkeypatch.setattr("falcon.cli.pending_jobs", state.pending_jobs, raising=False)
    monkeypatch.setattr("falcon.cli.run_jobs", state.run_jobs, raising=False)
    FakeAi.saved = []
    FakeAi.labeled = []
    return state


def run(*args: str) -> Any:
    return CliRunner().invoke(app, ["classify", *args])


def test_run_defaults_save_results_and_print_counts_only(env: Env) -> None:
    """Mục 8: mặc định `--days 14 --limit 200 --model haiku`; không in nội dung email."""
    result = run("run", "--rubric", "v001")
    assert result.exit_code == 0, result.output
    assert env.pending == [{"days": 14, "limit": 200}]
    (call,) = env.runs
    assert call["model"] == "haiku"
    assert call["rubric"].meta.version == "v001"
    assert call["jobs"] == env.jobs
    assert [g.email_id for g in FakeAi.saved] == [1]
    assert "SECRET" not in result.output
    assert "1" in result.output


def test_run_options(env: Env) -> None:
    """Mục 8."""
    result = run("run", "--rubric", "v001", "--days", "0", "--limit", "0", "--model", "opus-x")
    assert result.exit_code == 0, result.output
    assert env.pending == [{"days": 0, "limit": 0}]
    assert env.runs[0]["model"] == "opus-x"


def test_run_requires_rubric(env: Env) -> None:
    """Mục 8: `--rubric` bắt buộc, không tự lấy bản mới nhất."""
    result = run("run")
    assert result.exit_code == 2
    # CI (GITHUB_ACTIONS) ép rich in màu, mã ANSI cắt rời "--rubric".
    assert "--rubric" in re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert env.runs == []


def test_run_missing_rubric_file(env: Env) -> None:
    """Mục 8: thiếu rubric thì báo lỗi rõ và thoát."""
    result = run("run", "--rubric", "v009")
    assert result.exit_code == 1
    assert "v009" in result.output
    assert env.runs == []


def test_run_missing_token(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mục 8: thiếu `CLAUDE_CODE_OAUTH_TOKEN` thì báo lỗi rõ và thoát."""
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN")
    result = run("run", "--rubric", "v001")
    assert result.exit_code == 1
    assert "CLAUDE_CODE_OAUTH_TOKEN" in result.output
    assert env.runs == []


def test_run_loop_repeats_every_300_seconds(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Mục 1, 8: `--loop` lặp mỗi 300 giây."""
    delays: list[float] = []
    real_sleep = asyncio.sleep

    def record(seconds: float) -> None:
        delays.append(seconds)
        if len(delays) >= 2:
            raise StopLoop

    async def fake_async_sleep(seconds: float, result: Any = None) -> Any:
        if seconds >= 1:
            record(seconds)
            seconds = 0
        return await real_sleep(seconds, result)

    monkeypatch.setattr("time.sleep", record)
    monkeypatch.setattr("asyncio.sleep", fake_async_sleep)
    with pytest.raises(StopLoop):
        CliRunner().invoke(
            app, ["classify", "run", "--rubric", "v001", "--loop"], catch_exceptions=False
        )
    assert delays == [300, 300]
    assert len(env.pending) == 2


def test_report_without_rows(env: Env) -> None:
    """Mục 8: chưa có dòng nào thì báo và thoát mã 0."""
    result = run("report")
    assert result.exit_code == 0, result.output
    assert result.output.strip()


def test_report_with_rows(env: Env) -> None:
    """Mục 8: so với nhãn; không in lý do hay câu trích."""
    FakeAi.labeled = [(_group(), Channel.AGENCY)]
    result = run("report")
    assert result.exit_code == 0, result.output
    assert "agency" in result.output
    assert "high" in result.output
    assert "SECRET" not in result.output
    assert env.runs == []

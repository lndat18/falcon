"""Số liệu gửi Langfuse (tracing_spec.md)."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from claude_agent_sdk import ResultMessage

from falcon.agent import tracing

SECRET = "noi-dung-email-khach"


class FakeObservation:
    def __init__(self) -> None:
        self.fields: dict[str, Any] = {}
        self.ended = False

    def update(self, **fields: Any) -> None:
        self.fields.update(fields)

    def end(self) -> None:
        self.ended = True


class FakeClient:
    def __init__(self) -> None:
        self.started: list[dict[str, Any]] = []
        self.observation = FakeObservation()

    def start_observation(self, **kwargs: Any) -> FakeObservation:
        self.started.append(kwargs)
        return self.observation


def _result(**overrides: Any) -> ResultMessage:
    values: dict[str, Any] = {
        "subtype": "success",
        "duration_ms": 1200,
        "duration_api_ms": 900,
        "is_error": False,
        "num_turns": 1,
        "session_id": "s",
        "total_cost_usd": 0.03,
        "result": SECRET,
        "structured_output": {"text": SECRET},
        "model_usage": {
            "small": {"inputTokens": 1, "outputTokens": 2, "costUSD": 0.001},
            "big": {"inputTokens": 10, "outputTokens": 20, "costUSD": 0.029},
        },
    }
    return ResultMessage(**(values | overrides))


def _run(*messages: object, error: Exception | None = None) -> list[object]:
    async def stream() -> AsyncIterator[object]:
        for message in messages:
            yield message
        if error:
            raise error

    async def consume() -> list[object]:
        return [m async for m in tracing.traced("pickup.email", "opus", stream())]

    return asyncio.run(consume())


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> FakeClient:
    fake = FakeClient()
    monkeypatch.setattr(tracing, "_client", lambda: fake)
    return fake


def test_records_metrics_without_content(client: FakeClient) -> None:
    result = _result()
    assert _run(result) == [result]
    fields = client.observation.fields
    assert fields["usage_details"]["input"] == 11
    assert fields["usage_details"]["output"] == 22
    assert fields["cost_details"] == {"total": 0.03}
    assert fields["model"] == "big"
    assert client.observation.ended
    assert SECRET not in repr((client.started, fields))


def test_error_records_only_exception_type(client: FakeClient) -> None:
    with pytest.raises(RuntimeError):
        _run(error=RuntimeError(SECRET))
    assert client.observation.fields == {"level": "ERROR", "status_message": "RuntimeError"}
    assert client.observation.ended


def test_error_result_uses_subtype(client: FakeClient) -> None:
    _run(_result(is_error=True, subtype="error_max_turns", errors=[SECRET]))
    assert client.observation.fields["status_message"] == "error_max_turns"
    assert SECRET not in repr(client.observation.fields)


@pytest.mark.parametrize("missing", ["LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"])
def test_disabled_when_not_configured(monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    for name in ("LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv(missing, "")
    tracing._client.cache_clear()
    try:
        assert tracing._client() is None
    finally:
        tracing._client.cache_clear()

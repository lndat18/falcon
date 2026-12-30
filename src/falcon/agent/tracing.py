"""Ghi token, chi phí và thời gian của mỗi lượt gọi LLM sang Langfuse (tracing_spec.md).

Chỉ gửi số liệu: tên bước, model, token, chi phí, thời gian, mã shipment, loại lỗi.
Không gửi prompt, câu trả lời hay nội dung lỗi vì chúng chép nội dung email khách.
"""

import logging
import os
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Any

from claude_agent_sdk import ResultMessage
from langfuse import Langfuse, LangfuseGeneration, propagate_attributes

logger = logging.getLogger(__name__)

_shipment: ContextVar[str | None] = ContextVar("llm_shipment", default=None)

# Tên loại token: (khóa trong `model_usage`, khóa trong `usage`, tên gửi sang Langfuse).
_TOKEN_KEYS = (
    ("inputTokens", "input_tokens", "input"),
    ("outputTokens", "output_tokens", "output"),
    ("cacheReadInputTokens", "cache_read_input_tokens", "cache_read_input_tokens"),
    ("cacheCreationInputTokens", "cache_creation_input_tokens", "cache_creation_input_tokens"),
)


@contextmanager
def for_shipment(code: str | None) -> Iterator[None]:
    """Gắn mã shipment cho các lượt gọi LLM bên trong khối này."""
    token = _shipment.set(code)
    try:
        yield
    finally:
        _shipment.reset(token)


@lru_cache(maxsize=1)
def _client() -> Langfuse | None:
    """Client Langfuse, hoặc None khi chưa cấu hình đủ.

    Bắt buộc có `LANGFUSE_HOST`: bỏ trống thì SDK tự gửi lên Langfuse Cloud.
    """
    host = os.environ.get("LANGFUSE_HOST")
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY")
    secret_key = os.environ.get("LANGFUSE_SECRET_KEY")
    if not (host and public_key and secret_key):
        return None
    return Langfuse(
        base_url=host,
        public_key=public_key,
        secret_key=secret_key,
        # Chỉ xuất span do falcon tạo, không lấy span của thư viện khác (có thể chứa nội dung).
        should_export_span=lambda span: (
            span.instrumentation_scope is not None
            and span.instrumentation_scope.name == "langfuse-sdk"
        ),
    )


async def traced[T](step: str, model: str | None, messages: AsyncIterator[T]) -> AsyncIterator[T]:
    """Chuyển tiếp nguyên các message của `query(...)` và ghi số liệu của lượt đó.

    Chưa cấu hình Langfuse thì không làm gì thêm. Lỗi khi ghi số liệu chỉ được log,
    không làm hỏng lượt gọi.

    Args:
        step: Tên bước, ví dụ `pickup.email`.
        model: Model đã yêu cầu; model thật lấy từ kết quả nếu có.
        messages: Luồng message của Claude Agent SDK.

    Yields:
        Từng message, không đổi.

    """
    observation = _start(step, model)
    result: ResultMessage | None = None
    error: str | None = None
    try:
        async for message in messages:
            if isinstance(message, ResultMessage):
                result = message
            yield message
    except Exception as exc:
        error = type(exc).__name__  # chỉ tên loại: thông điệp có thể chép nội dung email
        raise
    finally:
        if observation is not None:
            _finish(observation, result, error)


def _start(step: str, model: str | None) -> LangfuseGeneration | None:
    try:
        client = _client()
        if client is None:
            return None
        code = _shipment.get()
        # Mã shipment là `session`, để xem tổng chi phí theo từng lô.
        with propagate_attributes(session_id=code, trace_name=step):
            return client.start_observation(name=step, as_type="generation", model=model)
    except Exception as exc:  # noqa: BLE001 - số liệu không được làm hỏng việc chính
        logger.warning("Không ghi được Langfuse: %s", type(exc).__name__)
        return None


def _finish(
    observation: LangfuseGeneration, result: ResultMessage | None, error: str | None
) -> None:
    try:
        fields: dict[str, Any] = {}
        if result is not None:
            fields = _metrics(result)
            if result.is_error:
                error = error or result.subtype
        elif error is None:
            error = "không có kết quả"
        if error:
            fields.update(level="ERROR", status_message=error)
        observation.update(**fields)
        observation.end()
    except Exception as exc:  # noqa: BLE001 - số liệu không được làm hỏng việc chính
        logger.warning("Không ghi được Langfuse: %s", type(exc).__name__)


def _metrics(result: ResultMessage) -> dict[str, Any]:
    """Số liệu của một lượt, cộng mọi model mà lượt đó đã dùng."""
    per_model = result.model_usage or {}
    usage: dict[str, int] = {}
    for model_key, usage_key, name in _TOKEN_KEYS:
        if per_model:
            usage[name] = sum(int(str(u.get(model_key) or 0)) for u in per_model.values())
        else:
            usage[name] = int((result.usage or {}).get(usage_key) or 0)
    fields: dict[str, Any] = {
        "usage_details": usage,
        "metadata": {
            "num_turns": result.num_turns,
            "duration_ms": result.duration_ms,
            "duration_api_ms": result.duration_api_ms,
        },
    }
    if result.total_cost_usd is not None:
        fields["cost_details"] = {"total": result.total_cost_usd}
    if per_model:
        fields["model"] = max(per_model, key=lambda m: per_model[m].get("costUSD") or 0)
    return fields

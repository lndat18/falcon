"""Gán nhóm bằng LLM cho các email code bỏ trống, để web hiện (`ai_groups_spec.md`).

`pending_jobs` chọn email, `run_jobs` gọi model và lưu qua `save`, `format_ai_report` so kết quả đã
lưu với nhãn người duyệt. Báo cáo và log không chứa nội dung email.
"""

import asyncio
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from psycopg import Connection
from psycopg.rows import DictRow
from pydantic import BaseModel

from falcon.agent.classification.email_classifier import (
    PROMPT_VERSION,
    ClassifyFn,
    EmailClassification,
    classify_email,
)
from falcon.agent.classification.rubric import Rubric
from falcon.agent.tracing import for_shipment
from falcon.backend.shipments.ai_groups import AiGroup, AiGroupRepository
from falcon.backend.shipments.gold import GoldRepository
from falcon.backend.shipments.models import EmailView, SignatureFields
from falcon.backend.shipments.parties import Channel, PartyDirectory, group_email
from falcon.backend.shipments.repository import ShipmentRepository

MAX_ATTEMPTS = 3
"""Email lỗi đủ số lượt này thì không thử lại nữa."""
_MAX_CONSECUTIVE_ERRORS = 5
_EPOCH = datetime.min.replace(tzinfo=UTC)


class Job(NamedTuple):
    """Một email cần chạy, kèm email của shipment để dựng input và đọc lùi."""

    code: str
    email_id: int
    emails: list[EmailView]


class RunSummary(BaseModel):
    """Số đếm của một lượt chạy."""

    classified: int = 0
    uncertain: int = 0
    error: int = 0
    aborted: bool = False


def pending_jobs(
    conn: Connection[DictRow],
    directory: PartyDirectory,
    *,
    now: datetime,
    days: int,
    limit: int,
) -> list[Job]:
    """Chọn các email cần AI: code bỏ trống, chưa có nhãn, không giữ riêng, chưa có kết quả.

    Args:
        conn: Kết nối PostgreSQL.
        directory: Bảng tra nhóm hiện tại.
        now: Thời điểm tính `days`.
        days: Chỉ lấy email gửi trong số ngày này; 0 là không giới hạn.
        limit: Số email tối đa; 0 là không giới hạn.

    Returns:
        Email mới nhất trước, mỗi email một lần, ngữ cảnh lấy ở mã shipment nhỏ nhất.

    """
    since = now - timedelta(days=days) if days else None
    repository, shipments = AiGroupRepository(conn), ShipmentRepository(conn)
    holdout = GoldRepository(conn).holdout_email_ids()
    found: dict[int, tuple[EmailView, Job]] = {}
    for code in repository.candidate_codes(since, MAX_ATTEMPTS):
        detail = shipments.get_shipment_detail(code)
        if detail is None:
            continue
        wanted = repository.pending_email_ids(code, since, MAX_ATTEMPTS)
        # Email giữ riêng cũng không được gửi đi làm ngữ cảnh đọc lùi.
        context = [e for e in detail.emails if e.id not in holdout]
        for email in context:
            if email.id not in wanted or email.id in found:
                continue
            if group_email(email, directory).group is None:
                found[email.id] = (email, Job(detail.code, email.id, context))
    newest = sorted(found.values(), key=lambda f: (f[0].sent_at or _EPOCH, f[0].id), reverse=True)
    jobs = [job for _, job in newest]
    return jobs[:limit] if limit else jobs


async def run_jobs(
    jobs: Sequence[Job],
    directory: PartyDirectory,
    *,
    model: str,
    rubric: Rubric | None,
    classify_fn: ClassifyFn,
    save: Callable[[AiGroup], None],
    parallel: int = 4,
    signatures: Mapping[str, SignatureFields] | None = None,
) -> RunSummary:
    """Gọi model cho từng email và lưu kết quả ngay khi có.

    Năm email lỗi liên tiếp (theo thứ tự hoàn thành) thì dừng lượt. Lỗi của lượt bị dừng, hoặc của
    lượt không có lần gọi nào thành công, không được lưu: thường là hết hạn mức hoặc mất mạng,
    không phải lỗi của riêng email nào.

    Args:
        jobs: Kết quả `pending_jobs`.
        directory: Bảng tra nhóm.
        model: Alias hoặc model id.
        rubric: Rubric mà `classify_fn` đang dùng.
        classify_fn: Hàm gọi model.
        save: Hàm lưu một kết quả; lỗi của nó được ném ra ngoài.
        parallel: Số email chạy cùng lúc.
        signatures: Trường chữ ký đã rút, đưa vào input.

    Returns:
        Số đếm của lượt, gồm cả lỗi không được lưu.

    """
    queue = deque(jobs)
    summary = RunSummary()
    errors: list[AiGroup] = []
    consecutive = 0

    async def worker() -> None:
        nonlocal consecutive
        while queue and not summary.aborted:
            job = queue.popleft()
            try:
                with for_shipment(job.code):
                    result = await classify_email(
                        job.email_id,
                        job.emails,
                        directory,
                        model=model,
                        classify_fn=classify_fn,
                        rubric=rubric,
                        signatures=signatures,
                    )
            except Exception as exc:  # noqa: BLE001 - một email lỗi không được dừng cả lượt
                errors.append(_error_group(job.email_id, exc, model, rubric))
                summary.error += 1
                consecutive += 1
                if consecutive >= _MAX_CONSECUTIVE_ERRORS:
                    summary.aborted = True
                continue
            consecutive = 0
            save(_to_ai_group(result))
            if result.final_status == "classified":
                summary.classified += 1
            else:
                summary.uncertain += 1

    # gather thay vì TaskGroup: lỗi của `save` ra ngoài nguyên loại, không bọc ExceptionGroup.
    await asyncio.gather(*(worker() for _ in range(max(1, parallel))))
    # Không có lần gọi nào thành công thì chưa chắc dịch vụ đang sống: đừng tính vào attempts.
    if not summary.aborted and (summary.classified or summary.uncertain):
        for error in errors:
            save(error)
    return summary


def format_ai_report(rows: Sequence[tuple[AiGroup, Channel]]) -> str:
    """Báo cáo độ đúng của kết quả AI đã lưu so với nhãn người duyệt.

    Args:
        rows: Kết quả `AiGroupRepository.list_labeled`.

    Returns:
        Nhiều dòng số đếm: tổng, theo mức chắc, theo nhóm (của nhãn); không có nội dung email.

    """
    if not rows:
        return "Chưa có email nào vừa có kết quả AI vừa có nhãn."
    classified = [(ai, gold) for ai, gold in rows if ai.status == "classified"]
    counts = {s: sum(ai.status == s for ai, _ in rows) for s in ("uncertain", "error")}
    lines = [
        f"Email có kết quả AI và có nhãn: {len(rows)}"
        f" (uncertain {counts['uncertain']}, error {counts['error']})",
        f"AI đúng trên email đã gán: {_accuracy(classified)}",
    ]
    for level in ("high", "medium"):
        subset = [(ai, gold) for ai, gold in classified if ai.confidence == level]
        lines.append(f"  {level:<9} {_accuracy(subset)}")
    lines.append("Theo nhóm (nhãn):")
    for party in Channel:
        subset = [(ai, gold) for ai, gold in classified if gold is party]
        if subset:
            lines.append(f"  {party.value:<9} {_accuracy(subset)}")
    return "\n".join(lines)


def _accuracy(rows: Sequence[tuple[AiGroup, Channel]]) -> str:
    if not rows:
        return "0/0"
    correct = sum(ai.party == gold for ai, gold in rows)
    return f"{correct}/{len(rows)} = {correct / len(rows):.1%}"


def _to_ai_group(result: EmailClassification) -> AiGroup:
    party = result.group or result.suggested_group
    return AiGroup(
        email_id=result.email_id,
        status=result.final_status,
        party=Channel(party) if party else None,
        confidence=result.confidence,
        reason=result.reason,
        evidence=result.evidence,
        rules=result.rules,
        model=result.model,
        prompt_version=result.prompt_version,
        rubric_version=result.rubric_version,
    )


def _error_group(email_id: int, exc: Exception, model: str, rubric: Rubric | None) -> AiGroup:
    """Dòng `error`; chỉ giữ tên lớp lỗi vì thông điệp có thể trích nội dung email."""
    return AiGroup(
        email_id=email_id,
        status="error",
        party=None,
        confidence=None,
        reason=type(exc).__name__,
        evidence=None,
        rules=[],
        model=model,
        prompt_version=PROMPT_VERSION,
        rubric_version=rubric.meta.version if rubric else None,
    )

"""`run_jobs` và `format_ai_report` (`ai_groups_spec.md` mục 6, 7, 8, 9) với `classify_fn` giả."""

import asyncio
import re
from collections.abc import Mapping
from typing import Any

import pytest

from falcon.agent.classification.ai_groups import (
    MAX_ATTEMPTS,
    Job,
    RunSummary,
    format_ai_report,
    run_jobs,
)
from falcon.agent.classification.email_classifier import PROMPT_VERSION, EmailVerdict
from falcon.agent.classification.rubric import Rubric, parse_rubric
from falcon.agent.cleaning.signature_llm import pending_blocks
from falcon.backend.shipments.ai_groups import AiGroup
from falcon.backend.shipments.models import SignatureFields
from falcon.backend.shipments.parties import Channel

from .classification_v3_data import DIRECTORY, STRANGER, mail
from .rubric_data import rubric_text


class Boom(RuntimeError):
    """Lỗi giả của `classify_fn`."""


class SaveError(Exception):
    """Lỗi giả của `save`."""


def _job(email_id: int) -> Job:
    email = mail(email_id, to=[STRANGER], subject=f"S-{email_id}", body=f"BODY-{email_id} here")
    return Job("AE-100", email_id, [email])


def _verdict(
    email_id: int,
    group: str | None = "agency",
    confidence: str | None = "high",
    evidence: str | None = None,
    rules: list[str] | None = None,
) -> EmailVerdict:
    return EmailVerdict.model_validate(
        {
            "status": "classified" if group else "need_context",
            "group": group,
            "confidence": confidence if group else None,
            "evidence": (evidence or f"BODY-{email_id} here") if group else None,
            "reason": f"REASON-{email_id}",
            "signals": [],
            "rules": rules or [],
        }
    )


class Model:
    """`classify_fn` giả: trả theo id, lỗi cho các id trong `failing`."""

    def __init__(
        self,
        failing: set[int] | None = None,
        answers: Mapping[int, EmailVerdict] | None = None,
        delays: Mapping[int, float] | None = None,
    ) -> None:
        self.failing = failing or set()
        self.answers = answers or {}
        self.delays = delays or {}
        self.calls: list[int] = []
        self.saved: list[AiGroup] = []
        self.saved_at_call: list[list[int]] = []
        self.running = 0
        self.peak = 0

    async def classify(self, prompt: str, model: str) -> EmailVerdict:
        match = re.search(r"^Subject: S-(\d+)$", prompt, re.M)  # khối đầu là current
        assert match is not None
        email_id = int(match.group(1))
        self.calls.append(email_id)
        self.saved_at_call.append([g.email_id for g in self.saved])
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            await asyncio.sleep(self.delays.get(email_id, 0))
            if email_id in self.failing:
                raise Boom(f"SECRET-{email_id}")
            return self.answers.get(email_id) or _verdict(email_id)
        finally:
            self.running -= 1


def _run(
    ids: list[int], model: Model, *, parallel: int = 1, rubric: Rubric | None = None
) -> RunSummary:
    return asyncio.run(
        run_jobs(
            [_job(i) for i in ids],
            DIRECTORY,
            model="haiku",
            rubric=rubric,
            classify_fn=model.classify,
            save=model.saved.append,
            parallel=parallel,
        )
    )


def _counts(summary: RunSummary) -> tuple[int, int, int, bool]:
    return summary.classified, summary.uncertain, summary.error, summary.aborted


def test_max_attempts_is_three() -> None:
    """Mục 6."""
    assert MAX_ATTEMPTS == 3


def test_no_jobs() -> None:
    """Mục 6."""
    model = Model()
    assert _counts(_run([], model)) == (0, 0, 0, False)
    assert model.calls == []
    assert model.saved == []


def test_classified_result_is_saved() -> None:
    """Mục 5, 6, 7: lưu đủ trường của một kết quả `classified`."""
    rubric = parse_rubric(rubric_text())
    model = Model(answers={2: _verdict(2, "shipper", "medium", rules=["R1"])})
    summary = _run([2], model, rubric=rubric)
    assert _counts(summary) == (1, 0, 0, False)
    (saved,) = model.saved
    assert saved.email_id == 2
    assert saved.status == "classified"
    assert saved.party is Channel.SHIPPER
    assert saved.confidence == "medium"
    assert saved.reason == "REASON-2"
    assert saved.evidence == "BODY-2 here"
    assert saved.rules == ["R1"]
    assert saved.model == "haiku"
    assert saved.prompt_version == PROMPT_VERSION
    assert saved.rubric_version == "v001"


def test_without_rubric_version_is_null() -> None:
    """Mục 6: `rubric` là `Rubric | None`."""
    model = Model()
    _run([2], model)
    assert model.saved[0].rubric_version is None


@pytest.mark.parametrize(
    ("verdict", "party"),
    [
        (_verdict(2, None), None),  # need_context
        (_verdict(2, "trucker", "low"), Channel.TRUCKER),
        (_verdict(2, "airline", "high", evidence="not in the prompt at all"), Channel.AIRLINE),
    ],
)
def test_uncertain_keeps_suggestion(verdict: EmailVerdict, party: Channel | None) -> None:
    """Mục 7: `party` khi `uncertain` là `suggested_group`."""
    model = Model(answers={2: verdict})
    summary = _run([2], model)
    assert _counts(summary) == (0, 1, 0, False)
    (saved,) = model.saved
    assert saved.status == "uncertain"
    assert saved.party == party
    assert saved.applied is False


def test_results_saved_after_each_email() -> None:
    """Mục 7: lưu ngay sau từng email, dừng giữa chừng không mất."""
    model = Model()
    _run([1, 2, 3], model)
    assert model.saved_at_call == [[], [1], [1, 2]]


def test_one_error_does_not_stop_others_and_is_saved_last() -> None:
    """Mục 1, 5, 7: lỗi một email thì chạy tiếp; dòng `error` chỉ lưu ở cuối lượt."""
    model = Model(failing={1})
    summary = _run([1, 2, 3], model)
    assert _counts(summary) == (2, 0, 1, False)
    assert [g.email_id for g in model.saved] == [2, 3, 1]
    error = model.saved[-1]
    assert error.status == "error"
    assert error.party is None
    assert error.confidence is None
    assert error.evidence is None
    assert error.reason == "Boom"  # tên lớp lỗi, không chứa thông điệp
    assert error.model == "haiku"
    assert error.prompt_version == PROMPT_VERSION


@pytest.mark.parametrize("count", [1, 2, 4])
def test_small_run_without_success_saves_no_error_row(count: int) -> None:
    """Mục 7: lượt 1-4 email toàn lỗi không bị dừng nhưng cũng không lưu dòng `error`."""
    ids = list(range(1, count + 1))
    model = Model(failing=set(ids))
    summary = _run(ids, model)
    assert _counts(summary) == (0, 0, count, False)
    assert model.calls == ids
    assert model.saved == []


def test_uncertain_counts_as_success_for_saving_errors() -> None:
    """Mục 7: `uncertain` cũng là gọi model thành công, nên dòng `error` được lưu."""
    model = Model(failing={1}, answers={2: _verdict(2, None)})
    summary = _run([1, 2], model)
    assert _counts(summary) == (0, 1, 1, False)
    assert [(g.email_id, g.status) for g in model.saved] == [(2, "uncertain"), (1, "error")]


def test_five_consecutive_errors_abort_and_save_no_error_row() -> None:
    """Mục 7, 9: năm lỗi liên tiếp dừng lượt, không lưu dòng `error` (không tăng `attempts`)."""
    ids = list(range(1, 11))
    model = Model(failing=set(ids))
    summary = _run(ids, model)
    assert _counts(summary) == (0, 0, 5, True)
    assert model.calls == [1, 2, 3, 4, 5]
    assert model.saved == []


def test_aborted_run_drops_earlier_errors_but_keeps_successes() -> None:
    """Mục 7: mọi dòng `error` của lượt bị dừng không lưu; `summary.error` vẫn đếm."""
    model = Model(failing={1, 3, 4, 5, 6, 7})
    summary = _run(list(range(1, 10)), model)
    assert _counts(summary) == (1, 0, 6, True)
    assert [g.email_id for g in model.saved] == [2]
    assert model.calls == [1, 2, 3, 4, 5, 6, 7]


def test_success_resets_consecutive_counter() -> None:
    """Mục 7: một email thành công đưa bộ đếm về 0."""
    failing = {1, 2, 3, 4, 6, 7, 8, 9}
    model = Model(failing=failing)
    summary = _run(list(range(1, 10)), model)
    assert _counts(summary) == (1, 0, 8, False)
    assert {g.email_id for g in model.saved if g.status == "error"} == failing


def test_consecutive_follows_completion_order_and_running_email_finishes() -> None:
    """Mục 7: "liên tiếp" theo thứ tự hoàn thành; email đang chạy dở được chạy nốt và lưu."""
    model = Model(failing={1, 2, 4, 5, 6}, delays={3: 0.05})
    summary = _run([1, 2, 3, 4, 5, 6], model, parallel=6)
    assert _counts(summary) == (1, 0, 5, True)
    assert [(g.email_id, g.status) for g in model.saved] == [(3, "classified")]


@pytest.mark.parametrize("parallel", [1, 3])
def test_parallel_limit(parallel: int) -> None:
    """Mục 6: `parallel` giới hạn số email chạy cùng lúc."""
    model = Model(delays={i: 0.01 for i in range(1, 8)})
    _run(list(range(1, 8)), model, parallel=parallel)
    assert model.peak <= parallel
    assert len(model.saved) == 7


def test_save_error_propagates() -> None:
    """Mục 7: lỗi từ `save` ném ra ngoài, không bị tính là lỗi của model."""

    def save(group: AiGroup) -> None:
        raise SaveError

    model = Model()
    caught: BaseException | None = None
    try:
        asyncio.run(
            run_jobs(
                [_job(1)],
                DIRECTORY,
                model="haiku",
                rubric=None,
                classify_fn=model.classify,
                save=save,
                parallel=1,
            )
        )
    except BaseExceptionGroup as group:
        caught = group.subgroup(SaveError)
    except SaveError as exc:
        caught = exc
    assert caught is not None


# --- format_ai_report ---


def _row(
    email_id: int, status: str, party: str | None, confidence: str | None, gold: str
) -> tuple[AiGroup, Channel]:
    data: dict[str, Any] = {
        "email_id": email_id,
        "status": status,
        "party": party,
        "confidence": confidence,
        "reason": "SECRET-REASON",
        "evidence": "SECRET-EVIDENCE",
        "rules": [],
        "model": "haiku",
        "prompt_version": "v3.0",
        "rubric_version": "v001",
    }
    return AiGroup.model_validate(data), Channel(gold)


def test_report_sections_without_email_content() -> None:
    """Mục 8: theo `high`/`medium`, theo nhóm, số `uncertain`, `error`; không in lý do/câu trích."""
    report = format_ai_report(
        [
            _row(1, "classified", "agency", "high", "agency"),
            _row(2, "classified", "shipper", "medium", "trucker"),
            _row(3, "uncertain", None, None, "airline"),
            _row(4, "error", None, None, "warehouse"),
        ]
    )
    for word in ("high", "medium", "agency", "uncertain", "error"):
        assert word in report
    assert "SECRET" not in report


@pytest.mark.parametrize("confidence", ["high", "medium"])
def test_report_reflects_accuracy(confidence: str) -> None:
    """Mục 1, 8: độ đúng so với nhãn người duyệt."""
    right = [_row(i, "classified", "agency", confidence, "agency") for i in (1, 2, 3)]
    wrong = [*right[:2], _row(3, "classified", "agency", confidence, "shipper")]
    assert format_ai_report(right) != format_ai_report(wrong)


# --- chữ ký (cleaning_spec.md mục 9) ---


@pytest.mark.parametrize("known", [True, False])
def test_run_jobs_passes_signatures_to_prompt(known: bool) -> None:
    """`run_jobs` nhận `signatures=` (tùy chọn) và truyền tiếp tới `classify_email`."""
    body = "Cargo ready.\n\nRegards,\nPat\nZeta Freight LLC\nTel: 555-010-2233"
    email = mail(1, sender=STRANGER, body=body)
    ((key, _),) = pending_blocks([email], set())
    prompts: list[str] = []

    async def classify(prompt: str, model: str) -> EmailVerdict:
        prompts.append(prompt)
        return _verdict(1, None)

    saved: list[AiGroup] = []
    asyncio.run(
        run_jobs(
            [Job("AE-100", 1, [email])],
            DIRECTORY,
            model="haiku",
            rubric=None,
            classify_fn=classify,
            save=saved.append,
            signatures={key: SignatureFields(company="Zeta Freight LLC")} if known else None,
        )
    )
    assert (f"Email: {STRANGER}\nZeta Freight LLC" in prompts[0]) is known
    assert ("Regards,\nPat" in prompts[0]) is not known

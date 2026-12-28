"""Test vòng `classify_email` với `classify_fn` giả (`classification_spec_v3.md` mục 5, 8).

Giả định đường import: `falcon.agent.classification.email_classifier` chứa `EmailVerdict`,
`EmailClassification`, `classify_email`; `lookback_chain` ở `...lookback`.
"""

import asyncio

import pytest

from falcon.agent.classification.email_classifier import (
    EmailClassification,
    EmailVerdict,
    classify_email,
)
from falcon.agent.classification.email_input import build_email_blocks
from falcon.agent.cleaning.signature_llm import pending_blocks
from falcon.backend.shipments.models import EmailView, SignatureFields

from .classification_v3_data import DIRECTORY, MARIA, at, mail

PHRASE = "Pls confirm if this shipment is ready for pickup"


def _emails(count: int = 6) -> list[EmailView]:
    """`count` email không header; email cuối (id = count) chứa PHRASE."""
    items = [mail(i, sent_at=at(i)) for i in range(1, count)]
    items.append(mail(count, sent_at=at(count), body=f"Hi Maria,\n{PHRASE}."))
    return items


def _verdict(
    status: str = "classified",
    group: str | None = "shipper",
    confidence: str | None = "high",
    evidence: str | None = PHRASE,
) -> EmailVerdict:
    return EmailVerdict.model_validate(
        {
            "status": status,
            "group": group if status == "classified" else None,
            "confidence": confidence if status == "classified" else None,
            "evidence": evidence if status == "classified" else None,
            "reason": "test",
            "signals": [],
        }
    )


class Script:
    """`classify_fn` giả: trả lần lượt các verdict, ghi lại prompt và model."""

    def __init__(self, *verdicts: EmailVerdict) -> None:
        self.verdicts = list(verdicts)
        self.prompts: list[str] = []
        self.models: list[str] = []

    async def __call__(self, prompt: str, model: str) -> EmailVerdict:
        self.prompts.append(prompt)
        self.models.append(model)
        return self.verdicts[min(len(self.prompts), len(self.verdicts)) - 1]


def _run(
    script: object, email_id: int = 6, emails: list[EmailView] | None = None, **kwargs: object
) -> EmailClassification:
    return asyncio.run(
        classify_email(
            email_id,
            emails if emails is not None else _emails(),
            DIRECTORY,
            model="fake-model",
            classify_fn=script,  # type: ignore[arg-type]
            **kwargs,  # type: ignore[arg-type]
        )
    )


def test_high_confidence_stops_at_zero_lookback() -> None:
    """Mục 5.2: high -> dừng ngay, không lùi."""
    script = Script(_verdict(confidence="high"))
    result = _run(script)
    assert len(script.prompts) == 1
    assert result.final_status == "classified"
    assert result.group == "shipper"
    assert result.confidence == "high"
    assert result.lookback_email_ids == []
    assert result.email_id == 6
    assert result.evidence_found is True
    assert script.models == ["fake-model"]
    assert result.model == "fake-model"
    assert result.prompt_version  # mục 6: có PROMPT_VERSION


def test_medium_confidence_stops_at_zero_lookback() -> None:
    """Mục 5.2: medium cũng dừng."""
    script = Script(_verdict(confidence="medium"))
    result = _run(script)
    assert len(script.prompts) == 1
    assert result.final_status == "classified"


def test_first_prompt_contains_only_current() -> None:
    """Mục 5.1: lần đầu chỉ có current."""
    script = Script(_verdict())
    _run(script)
    assert script.prompts[0].count("<email ") == 1
    assert 'role="current"' in script.prompts[0]


def test_need_context_then_classified_looks_back_one_at_a_time() -> None:
    """Mục 5.3: need_context -> thêm đúng một email lùi mỗi lần, gần nhất trước."""
    script = Script(_verdict("need_context"), _verdict("need_context"), _verdict())
    result = _run(script)
    assert len(script.prompts) == 3
    assert [p.count("<email ") for p in script.prompts] == [1, 2, 3]
    assert result.lookback_email_ids == [5, 4]
    assert result.final_status == "classified"
    assert 'role="previous-1"' in script.prompts[1]
    assert 'role="previous-2"' in script.prompts[2]
    assert "Unique body line 5" in script.prompts[1]
    assert "Unique body line 4" in script.prompts[2]


def test_low_confidence_triggers_lookback() -> None:
    """Mục 5.3: classified nhưng low -> lùi."""
    script = Script(_verdict(confidence="low"), _verdict(confidence="high"))
    result = _run(script)
    assert len(script.prompts) == 2
    assert result.lookback_email_ids == [5]
    assert result.final_status == "classified"
    assert result.group == "shipper"
    assert result.confidence == "high"


def test_three_lookbacks_still_need_context_is_uncertain() -> None:
    """Mục 5.4/5.5: đã lùi 3 mà vẫn need_context -> uncertain, đúng 4 lần gọi."""
    script = Script(_verdict("need_context"))
    result = _run(script)
    assert len(script.prompts) == 4
    assert result.lookback_email_ids == [5, 4, 3]
    assert result.final_status == "uncertain"
    assert result.group is None


def test_low_after_three_lookbacks_is_uncertain_with_no_group() -> None:
    """Mục 5.4: low sau 3 lần lùi -> uncertain, group=None dù model gợi ý nhóm."""
    script = Script(_verdict(group="agency", confidence="low"))
    result = _run(script)
    assert len(script.prompts) == 4
    assert result.final_status == "uncertain"
    assert result.group is None


def test_runs_out_of_previous_emails_early_is_uncertain() -> None:
    """Mục 5.4: hết email trước sớm hơn 3 -> uncertain."""
    emails = _emails(3)
    script = Script(_verdict("need_context"))
    result = _run(script, email_id=3, emails=emails)
    assert len(script.prompts) == 3  # lần 0 + 2 email lùi
    assert result.lookback_email_ids == [2, 1]
    assert result.final_status == "uncertain"
    assert result.group is None


def test_first_email_need_context_is_uncertain_without_lookback() -> None:
    """Mục 5.4: email đầu shipment không có gì để lùi."""
    emails = _emails(3)
    script = Script(_verdict("need_context"))
    result = _run(script, email_id=1, emails=emails)
    assert len(script.prompts) == 1
    assert result.lookback_email_ids == []
    assert result.final_status == "uncertain"


def test_never_sends_four_previous_blocks() -> None:
    """Mục 5.5/8: model có đòi mãi, prompt không bao giờ có hơn 3 khối previous."""
    script = Script(_verdict("need_context"))
    _run(script, emails=_emails(10), email_id=10)
    for prompt in script.prompts:
        assert prompt.count("<email ") <= 4
        assert 'role="previous-4"' not in prompt


def test_evidence_not_in_prompt_is_uncertain() -> None:
    """Mục 5.7: evidence bịa -> evidence_found=False và uncertain."""
    script = Script(_verdict(confidence="high", evidence="a sentence nobody wrote"))
    result = _run(script)
    assert result.evidence_found is False
    assert result.final_status == "uncertain"


def test_evidence_match_ignores_case_and_whitespace() -> None:
    """Mục 5 (EmailClassification.evidence_found): gộp khoảng trắng, không phân biệt hoa thường."""
    messy = "PLS   confirm if this\nshipment is READY for pickup"
    script = Script(_verdict(evidence=messy))
    result = _run(script)
    assert result.evidence_found is True
    assert result.final_status == "classified"


def test_classify_fn_error_propagates() -> None:
    """Mục 5.6: lỗi của classify_fn lan ra, không thành uncertain."""

    async def boom(prompt: str, model: str) -> EmailVerdict:
        raise TimeoutError("model timed out")

    with pytest.raises(TimeoutError):
        _run(boom)


def test_error_after_lookback_also_propagates() -> None:
    """Mục 5.6: lỗi ở lượt sau khi đã lùi vẫn lan ra."""
    calls = 0

    async def flaky(prompt: str, model: str) -> EmailVerdict:
        nonlocal calls
        calls += 1
        if calls == 1:
            return _verdict("need_context")
        raise RuntimeError("bad schema")

    with pytest.raises(RuntimeError):
        _run(flaky)


def test_unknown_email_id_raises_keyerror() -> None:
    """Mục 5: email_id không có trong emails -> KeyError."""
    with pytest.raises(KeyError):
        _run(Script(_verdict()), email_id=999)


def test_precomputed_blocks_are_used() -> None:
    """Mục 5: `blocks` dựng sẵn được dùng thay vì dựng lại."""
    emails = _emails()
    blocks = build_email_blocks(emails, DIRECTORY)
    script = Script(_verdict())
    result = _run(script, emails=emails, blocks=blocks)
    assert result.final_status == "classified"
    assert blocks[6].text.split("\n", 1)[1] in script.prompts[0]


def test_internal_addresses_passed_through() -> None:
    """Mục 5: internal_addresses chuyển cho bước dựng khối."""
    gmail = "staff@gmail.example"
    emails = [mail(1, sender=gmail, to=[MARIA], body=PHRASE)]
    script = Script(_verdict())
    _run(script, email_id=1, emails=emails, internal_addresses=frozenset({gmail}))
    from_line = next(ln for ln in script.prompts[0].splitlines() if ln.startswith("From:"))
    assert "[internal]" in from_line


def test_signatures_reach_the_prompt() -> None:
    """`cleaning_spec.md` mục 9: `classify_email` nhận `signatures=` cho bước dựng khối."""
    body = f"{PHRASE}\n\nRegards,\nMaria\nZeta Freight LLC\nTel: 555-010-2233"
    emails = [mail(1, sender=MARIA, body=body)]
    ((key, _),) = pending_blocks(emails, set())
    script = Script(_verdict())
    _run(
        script,
        email_id=1,
        emails=emails,
        signatures={key: SignatureFields(company="Zeta Freight LLC")},
    )
    assert f"\n--\nMaria\nEmail: {MARIA}\nZeta Freight LLC" in script.prompts[0]
    assert "Tel: 555-010-2233" not in script.prompts[0]

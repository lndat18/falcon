"""Test phần Haiku dùng rubric ở `email_classifier` (`rubric_spec.md` mục 6, 9)."""

import asyncio
from typing import Any
from unittest.mock import MagicMock

import pytest
from claude_agent_sdk import ResultMessage

from falcon.agent.classification.email_classifier import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    EmailClassification,
    EmailVerdict,
    build_system_prompt,
    classify_email,
    make_claude_classify_fn,
)
from falcon.agent.classification.rubric import Rubric, parse_rubric

from .classification_v3_data import DIRECTORY, at, mail
from .rubric_data import rubric_body, rubric_text

PHRASE = "Pls confirm if this shipment is ready for pickup"


def _rubric() -> Rubric:
    return parse_rubric(rubric_text(rubric_body(extra="RUBRIC-MARK-XYZ"), version="v002"))


def _raw(rules: list[str] | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "status": "classified",
        "group": "shipper",
        "confidence": "high",
        "evidence": PHRASE,
        "reason": "test",
        "signals": [],
    }
    if rules is not None:
        data["rules"] = rules
    return data


def _run(rules: list[str], rubric: Rubric | None) -> tuple[EmailClassification, int]:
    calls = 0

    async def fake(prompt: str, model: str) -> EmailVerdict:
        nonlocal calls
        calls += 1
        return EmailVerdict.model_validate(_raw(rules))

    emails = [mail(1, sent_at=at(1)), mail(2, sent_at=at(2), body=f"{PHRASE}.")]
    result = asyncio.run(
        classify_email(2, emails, DIRECTORY, model="haiku", classify_fn=fake, rubric=rubric)
    )
    return result, calls


def test_verdict_rules_default_empty() -> None:
    """Mục 6."""
    assert EmailVerdict.model_validate(_raw()).rules == []


def test_system_prompt_without_rubric_is_v3() -> None:
    """Mục 6, 9."""
    assert build_system_prompt(None) == SYSTEM_PROMPT
    assert PROMPT_VERSION == "v3.0"


def test_system_prompt_with_rubric_at_the_end() -> None:
    """Mục 6: rubric đặt cuối, trong thẻ kèm version, giống nhau mọi lần."""
    prompt = build_system_prompt(_rubric())
    assert prompt.startswith(SYSTEM_PROMPT)
    assert prompt.rstrip().endswith("</rubric>")
    opening = prompt.index('<rubric version="v002">')
    assert opening >= len(SYSTEM_PROMPT)
    assert prompt.index("RUBRIC-MARK-XYZ") > opening
    assert "### R1 [shipper]" in prompt[opening:]
    assert "rules" in prompt[len(SYSTEM_PROMPT) :]
    assert build_system_prompt(_rubric()) == prompt


def test_rules_copied_and_version_recorded() -> None:
    """Mục 6."""
    result, _ = _run(["R1", "R2"], _rubric())
    assert result.rules == ["R1", "R2"]
    assert result.unknown_rules == []
    assert result.rubric_version == "v002"
    assert result.final_status == "classified"
    assert result.group == "shipper"


def test_some_unknown_rules_stays_classified() -> None:
    """Mục 6: mã lạ vào `unknown_rules`."""
    result, _ = _run(["R1", "R99"], _rubric())
    assert result.unknown_rules == ["R99"]
    assert result.final_status == "classified"
    assert result.group == "shipper"


def test_all_unknown_rules_is_uncertain() -> None:
    """Mục 6: mọi mã đều lạ -> uncertain như bằng chứng bịa; vòng đọc lùi không đổi."""
    result, calls = _run(["R98", "R99"], _rubric())
    assert result.unknown_rules == ["R98", "R99"]
    assert result.final_status == "uncertain"
    assert result.group is None
    assert result.suggested_group == "shipper"
    assert calls == 1


def test_empty_rules_with_rubric_is_classified() -> None:
    """Mục 6: chỉ uncertain khi danh sách không rỗng."""
    result, _ = _run([], _rubric())
    assert result.final_status == "classified"
    assert result.rules == []
    assert result.unknown_rules == []


def test_without_rubric_behaves_like_v3() -> None:
    """Mục 6, 9."""
    result, _ = _run([], None)
    assert result.rules == []
    assert result.unknown_rules == []
    assert result.rubric_version is None
    assert result.prompt_version == PROMPT_VERSION
    assert result.final_status == "classified"


@pytest.mark.parametrize("with_rubric", [True, False])
def test_claude_classify_fn_uses_system_prompt_and_locks_session(
    monkeypatch: pytest.MonkeyPatch, with_rubric: bool
) -> None:
    """Mục 6: `classify_fn` thật dùng `build_system_prompt(rubric)`, khóa phiên như v3."""
    seen: dict[str, Any] = {}

    async def fake_query(*, prompt: str, options: Any) -> Any:
        seen["options"] = options
        message = MagicMock(spec=ResultMessage)
        message.is_error = False
        message.structured_output = _raw(["R1"])
        yield message

    monkeypatch.setattr("falcon.agent.classification.email_classifier.query", fake_query)
    rubric = _rubric() if with_rubric else None
    verdict = asyncio.run(make_claude_classify_fn(rubric)("PROMPT", "haiku"))
    assert verdict.rules == ["R1"]
    options = seen["options"]
    assert options.system_prompt == build_system_prompt(rubric)
    assert options.model == "haiku"
    assert options.tools == []
    assert options.setting_sources == []
    assert options.max_turns == 3

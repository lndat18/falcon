"""Test `falcon.agent.classification.distill` (`rubric_spec.md` mục 5, 9), hàm model giả.

Việc bỏ đề xuất đã có trong bảng tra được test ở CLI (`tests/backend/test_rubric_cli.py`) vì chữ
ký `distill_rubric` trong spec không nhận bảng tra.
"""

import asyncio
import os
import tempfile
from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from claude_agent_sdk import ResultMessage

from falcon.agent.classification.distill import (
    DevEmail,
    DevError,
    DistillOutput,
    DomainProposal,
    build_dev_set,
    distill_rubric,
    distill_with_claude,
    render_distill_prompt,
)
from falcon.agent.classification.email_input import build_email_blocks, render_prompt
from falcon.agent.classification.rubric import RubricError, parse_rubric
from falcon.backend.shipments.models import ShipmentDetail
from falcon.backend.shipments.parties import Channel

from .classification_v3_data import DIRECTORY, MARIA, STRANGER, at, mail
from .rubric_data import rubric_body, rubric_text


def _shipments() -> list[ShipmentDetail]:
    """Cố ý đưa vào ngược thứ tự mã và thứ tự thời gian."""
    first = [
        mail(13, sent_at=at(3), to=[STRANGER], body="BODY-13"),
        mail(12, sent_at=at(2), body="BODY-12"),
        mail(11, sent_at=at(1), body="BODY-11"),
    ]
    second = [mail(21, sent_at=at(4), body="BODY-21")]
    return [
        ShipmentDetail(code="AE-2", emails=second),
        ShipmentDetail(code="AE-1", emails=first),
    ]


LABELS = {12: Channel.SHIPPER, 13: Channel.TRUCKER, 21: Channel.AGENCY}


def _dev_set() -> list[DevEmail]:
    return build_dev_set(_shipments(), LABELS, frozenset(), DIRECTORY)


def _dev(
    ref: str = "dev 7#41", gold: str = "shipper", code: str = "unknown", block: str = "BLOCK-A"
) -> DevEmail:
    return DevEmail.model_validate(
        {"ref": ref, "block": block, "gold": gold, "code_prediction": code}
    )


def _error(ref: str = "dev 7#41") -> DevError:
    return DevError.model_validate(
        {
            "ref": ref,
            "gold": "shipper",
            "predicted": "uncertain",
            "rules": ["R7"],
            "reason": "HAIKU-REASON-XYZ",
        }
    )


def _proposal(key: str, party: str = "trucker") -> DomainProposal:
    return DomainProposal.model_validate(
        {"key": key, "party": party, "examples": ["dev 7#41"], "reason": "vì vậy"}
    )


class FakeDistill:
    """`distill_fn` giả, ghi lại prompt và model."""

    def __init__(
        self, body: str | None = None, proposals: list[DomainProposal] | None = None
    ) -> None:
        self.output = DistillOutput(
            rubric_body=rubric_body() if body is None else body,
            domain_proposals=proposals or [],
            notes="NOTES-XYZ",
        )
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, prompt: str, model: str) -> DistillOutput:
        self.calls.append((prompt, model))
        return self.output


def _distill(fn: Any, dev: list[DevEmail] | None = None, **kwargs: Any) -> Any:
    kwargs.setdefault("forbidden", set())
    items = [_dev(), _dev("dev 7#42"), _dev("dev 9#1")] if dev is None else dev
    return asyncio.run(distill_rubric(items, model="fake-model", distill_fn=fn, **kwargs))


# --- build_dev_set ---


def test_dev_set_only_labeled_with_refs_by_code_and_web_number() -> None:
    """Mục 5.1: chỉ email có nhãn; k theo mã; #n đếm mọi email theo thời gian."""
    dev = _dev_set()
    assert [d.ref for d in dev] == ["dev 1#2", "dev 1#3", "dev 2#1"]
    assert [d.gold for d in dev] == ["shipper", "trucker", "agency"]


def test_dev_set_block_is_v3_current_block() -> None:
    """Mục 5 (`DevEmail.block`): khối v3, role="current"."""
    shipment = _shipments()[1]
    blocks = build_email_blocks(shipment.emails, DIRECTORY)
    assert _dev_set()[0].block == render_prompt(blocks[12], [])


def test_dev_set_code_prediction() -> None:
    """Mục 5: nhóm do `group_email` gán, hoặc unknown."""
    assert [d.code_prediction for d in _dev_set()] == ["shipper", "unknown", "shipper"]


def test_dev_set_rejects_holdout_email() -> None:
    """Mục 5.1: email giữ riêng lọt vào -> ValueError."""
    with pytest.raises(ValueError):
        build_dev_set(_shipments(), LABELS, frozenset({13}), DIRECTORY)


def test_dev_set_rejects_holdout_email_shared_by_two_shipments() -> None:
    """Mục 5.1: email nằm trong cả shipment dev và giữ riêng vẫn bị chặn."""
    shared = mail(50, sent_at=at(2), to=[MARIA], body="BODY-50")
    shipments = [ShipmentDetail(code=code, emails=[shared]) for code in ("AE-1", "AE-2")]
    with pytest.raises(ValueError):
        build_dev_set(shipments, {50: Channel.SHIPPER}, frozenset({50}), DIRECTORY)


# --- render_distill_prompt ---


def test_prompt_has_groups_format_refs_and_blocks() -> None:
    """Mục 5.2."""
    prompt = render_distill_prompt([_dev(block="BLOCK-A"), _dev("dev 8#52", block="BLOCK-B")])
    for group in ("shipper", "agency", "airline", "warehouse", "trucker", "internal"):
        assert group in prompt
    for piece in ("dev 7#41", "dev 8#52", "BLOCK-A", "BLOCK-B"):
        assert piece in prompt
    assert "###" in prompt  # định dạng rubric mục 3


def test_prompt_carries_gold_label() -> None:
    """Mục 5.2: mọi DevEmail kèm nhãn gold."""
    assert render_distill_prompt([_dev(gold="warehouse")]) != render_distill_prompt(
        [_dev(gold="trucker")]
    )


def test_prompt_carries_code_prediction() -> None:
    """Mục 5.2: kèm nhóm code."""
    assert render_distill_prompt([_dev(code="conflict")]) != render_distill_prompt(
        [_dev(code="airline")]
    )


def test_prompt_with_previous_and_errors() -> None:
    """Mục 5.2: vòng sửa có rubric cũ và danh sách lỗi."""
    previous = parse_rubric(rubric_text(rubric_body(extra="OLD-RUBRIC-XYZ")))
    prompt = render_distill_prompt([_dev()], previous, [_error()])
    assert "OLD-RUBRIC-XYZ" in prompt
    assert "HAIKU-REASON-XYZ" in prompt
    assert "R7" in prompt


def test_prompt_without_previous_and_errors() -> None:
    """Mục 5.2, 9: không truyền thì không có."""
    prompt = render_distill_prompt([_dev()])
    assert "OLD-RUBRIC-XYZ" not in prompt
    assert "HAIKU-REASON-XYZ" not in prompt


# --- distill_rubric ---


def test_distill_first_version_front_matter() -> None:
    """Mục 5.4: code thêm front matter."""
    fn = FakeDistill()
    rubric, proposals, notes = _distill(fn)
    assert rubric.meta.version == "v001"
    assert rubric.meta.parent is None
    assert rubric.meta.model == "fake-model"
    assert rubric.meta.dev_shipments == 2  # k = 7 và 9
    assert rubric.meta.dev_emails == 3
    assert rubric.meta.created.utcoffset() == timedelta(0)
    assert rubric.rule_ids == ["R1", "R2"]
    assert proposals == []
    assert notes == "NOTES-XYZ"
    assert len(fn.calls) == 1
    assert fn.calls[0][1] == "fake-model"
    assert "dev 7#41" in fn.calls[0][0]


def test_distill_next_version_and_parent() -> None:
    """Mục 5.4: version kế tiếp, parent là rubric cũ."""
    previous = parse_rubric(rubric_text(version="v002", parent="v001"))
    rubric, _, _ = _distill(FakeDistill(), previous=previous)
    assert rubric.meta.version == "v003"
    assert rubric.meta.parent == "v002"


def test_distill_rejects_customer_name() -> None:
    """Mục 5.4: rubric chứa tên khách -> RubricError."""
    fn = FakeDistill(body=rubric_body(extra="Example-Freight.com"))
    with pytest.raises(RubricError):
        _distill(fn, forbidden={"example-freight.com"})


def test_distill_validates_against_previous() -> None:
    """Mục 5.4: validate với `previous` (không dùng lại mã đã xóa)."""
    previous = parse_rubric(rubric_text(rubric_body((("R1", "shipper"), ("R3", "agency")))))
    with pytest.raises(RubricError):
        _distill(FakeDistill(body=rubric_body()), previous=previous)


def test_distill_unknown_error_ref() -> None:
    """Mục 5.3: ref lỗi không có trong dev -> ValueError."""
    previous = parse_rubric(rubric_text())
    with pytest.raises(ValueError, match="."):
        _distill(FakeDistill(), previous=previous, errors=[_error("dev 99#99")])


def test_distill_passes_previous_and_errors_to_model() -> None:
    """Mục 5.2."""
    fn = FakeDistill()
    previous = parse_rubric(rubric_text(rubric_body(extra="OLD-RUBRIC-XYZ")))
    _distill(fn, previous=previous, errors=[_error()])
    assert "OLD-RUBRIC-XYZ" in fn.calls[0][0]
    assert "HAIKU-REASON-XYZ" in fn.calls[0][0]


def test_distill_drops_baylink_proposals() -> None:
    """Mục 5.5: bỏ key là domain Baylink."""
    fn = FakeDistill(proposals=[_proposal("baylinkusa.com"), _proposal("newco.example")])
    _, proposals, _ = _distill(fn)
    assert [p.key for p in proposals] == ["newco.example"]


def test_distill_fn_error_raises_without_email_content() -> None:
    """Mục 5.6."""

    async def boom(prompt: str, model: str) -> DistillOutput:
        raise RuntimeError("model down")

    with pytest.raises(RuntimeError) as caught:
        _distill(boom, dev=[_dev(block="SECRET-BODY-XYZ")])
    assert "SECRET-BODY-XYZ" not in str(caught.value)


# --- distill_with_claude ---


def test_distill_with_claude_locks_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mục 5: không công cụ, không cấu hình dự án, một lượt, cwd tạm rỗng, json_schema."""
    seen: dict[str, Any] = {}

    async def fake_query(*, prompt: str, options: Any) -> Any:
        seen.update(prompt=prompt, options=options, cwd_files=os.listdir(options.cwd))
        message = MagicMock(spec=ResultMessage)
        message.is_error = False
        message.structured_output = {
            "rubric_body": "B",
            "domain_proposals": [],
            "notes": "N",
        }
        yield message

    monkeypatch.setattr("falcon.agent.classification.distill.query", fake_query)
    output = asyncio.run(distill_with_claude("PROMPT", "opus"))
    assert output.rubric_body == "B"
    options = seen["options"]
    assert seen["prompt"] == "PROMPT"
    assert options.model == "opus"
    assert options.tools == []
    assert options.setting_sources == []
    assert options.max_turns == 3
    assert str(options.cwd).startswith(tempfile.gettempdir())
    assert seen["cwd_files"] == []
    assert options.output_format == {
        "type": "json_schema",
        "schema": DistillOutput.model_json_schema(),
    }

"""Test chọn khối cần rút và `resolve_signatures` (`cleaning_spec.md` mục 5, 9), model giả.

Dữ liệu bịa hoàn toàn.
"""

import asyncio
import inspect
import logging

import pytest

from falcon.agent.cleaning.signature import block_key
from falcon.agent.cleaning.signature_llm import (
    extract_with_claude,
    pending_blocks,
    resolve_signatures,
)
from falcon.backend.shipments.models import SignatureFields

from .classification_v3_data import MARIA, OPS, mail

SIGNATURE = "Regards,\nMaria Lopez\nZeta Freight LLC\nTel: 555-010-2233"


# --- pending_blocks ---


def test_pending_blocks_external_block_with_key_mục_9() -> None:
    email = mail(1, sender=MARIA, to=[OPS], body=f"Cargo is ready.\n\n{SIGNATURE}")
    ((key, block),) = pending_blocks([email], set())
    assert key == block_key(MARIA, block)
    assert "Zeta Freight LLC" in block
    assert "Cargo is ready." not in block


def test_pending_blocks_includes_baylink_senders_mục_5() -> None:
    gmail = "staff@gmail.example"
    emails = [
        mail(1, sender=OPS, body=f"Booked.\n\n{SIGNATURE}"),
        mail(2, sender=gmail, body=f"Booked.\n\n{SIGNATURE}"),
    ]
    pending = pending_blocks(emails, set())
    assert len(pending) == 2
    for sender, (key, block) in zip((OPS, gmail), pending, strict=True):
        assert key == block_key(sender, block)
        assert "Zeta Freight LLC" in block


def test_pending_blocks_has_no_internal_addresses_param_mục_9() -> None:
    assert list(inspect.signature(pending_blocks).parameters) == ["emails", "known", "only"]


def test_pending_blocks_without_signature_is_empty_mục_9() -> None:
    assert pending_blocks([mail(1, sender=MARIA, body="Cargo is ready.")], set()) == []


def test_pending_blocks_one_key_despite_image_codes_mục_2_4_1() -> None:
    """Mục 2, 4.1: mã ảnh khác nhau ở mỗi email không tạo khối mới."""
    emails = [
        mail(i, sender=MARIA, body=f"Content {i}.\n\n{SIGNATURE}\n[cid:image00{i}.png@0{i}]")
        for i in (1, 2, 3)
    ]
    ((_, block),) = pending_blocks(emails, set())
    assert "[cid:" not in block


def test_pending_blocks_drop_disclaimer_mục_4_3() -> None:
    body = f"Content.\n\n{SIGNATURE}\n\nCONFIDENTIALITY NOTICE: SECRET-NOTICE."
    ((_, block),) = pending_blocks([mail(1, sender=MARIA, body=body)], set())
    assert "SECRET-NOTICE" not in block


def test_pending_blocks_only_from_new_part_mục_9() -> None:
    quote = "-----Original Message-----\n" + SIGNATURE
    email = mail(1, sender=MARIA, body=f"Cargo is ready.\n\n{quote}")
    assert pending_blocks([email], set()) == []


def test_pending_blocks_repeated_lines_without_closer_mục_4_4() -> None:
    tail = "Maria Lopez\nZeta Freight LLC\nTel: 555-010-2233"
    emails = [mail(i, sender=MARIA, body=f"Content {i}.\n{tail}") for i in (1, 2, 3)]
    ((_, block),) = pending_blocks(emails, set())
    assert "Zeta Freight LLC" in block
    assert "Content" not in block


def test_pending_blocks_skips_known_keys_mục_9() -> None:
    emails = [mail(1, sender=MARIA, body=f"Content.\n\n{SIGNATURE}")]
    ((key, _),) = pending_blocks(emails, set())
    assert pending_blocks(emails, {key}) == []


# --- resolve_signatures ---


class Model:
    """`extract_fn` giả: trả theo khối; khối trong `failing` thì lỗi."""

    def __init__(
        self,
        answers: dict[str, SignatureFields] | None = None,
        failing: set[str] | None = None,
    ) -> None:
        self.answers = answers or {}
        self.failing = failing or set()
        self.calls: list[tuple[str, str]] = []
        self.saved: list[tuple[str, SignatureFields]] = []

    async def extract(self, block: str, model: str) -> SignatureFields:
        self.calls.append((block, model))
        if block in self.failing:
            raise RuntimeError(f"SECRET-ERROR {block}")
        return self.answers.get(block, SignatureFields(company=block))

    def save(self, key: str, fields: SignatureFields) -> None:
        self.saved.append((key, fields))


def _pending(count: int) -> list[tuple[str, str]]:
    return [(f"k{i}", f"BLOCK-{i:02d} Zeta LLC") for i in range(count)]


def _resolve(model: Model, pending: list[tuple[str, str]]) -> tuple[int, int, int]:
    summary = asyncio.run(resolve_signatures(pending, model.extract, "haiku", model.save))
    return summary.extracted, summary.empty, summary.error


def test_resolve_saves_verified_fields_mục_5() -> None:
    block = "Maria Lopez\nZeta Freight LLC\nTel: 555-010-2233"
    model = Model({block: SignatureFields(company="Zeta Freight LLC", phone="555-010-7777")})
    assert _resolve(model, [("k1", block)]) == (1, 0, 0)
    assert model.calls == [(block, "haiku")]
    assert model.saved == [("k1", SignatureFields(company="Zeta Freight LLC"))]


@pytest.mark.parametrize(
    "answer",
    [SignatureFields(), SignatureFields(company="Invented Cargo Inc")],
    ids=["nothing", "all_invented"],
)
def test_resolve_saves_empty_result_mục_9(answer: SignatureFields) -> None:
    model = Model({"Zeta": answer})
    assert _resolve(model, [("k1", "Zeta")]) == (0, 1, 0)
    assert model.saved == [("k1", SignatureFields())]


def test_resolve_error_is_not_saved_and_run_continues_mục_9() -> None:
    pending = _pending(3)
    model = Model(failing={pending[0][1]})
    assert _resolve(model, pending) == (2, 0, 1)
    assert [key for key, _ in model.saved] == ["k1", "k2"]


def test_resolve_stops_after_five_consecutive_errors_mục_9() -> None:
    pending = _pending(12)
    model = Model(failing={block for _, block in pending})
    assert _resolve(model, pending) == (0, 0, 5)
    assert len(model.calls) == 5
    assert model.saved == []


def test_resolve_success_resets_error_count_mục_9() -> None:
    pending = _pending(10)
    model = Model(failing={block for i, (_, block) in enumerate(pending) if i not in (4, 9)})
    assert _resolve(model, pending) == (2, 0, 8)
    assert len(model.calls) == 10


def test_resolve_does_not_log_block_content_mục_5(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    pending = [("k1", "SECRET-BLOCK-1"), ("k2", "SECRET-BLOCK-2")]
    _resolve(Model(failing={"SECRET-BLOCK-1"}), pending)
    assert "SECRET" not in caplog.text


def test_extract_with_claude_is_async_mục_9() -> None:
    """`ExtractFn` trả `Awaitable`; không gọi Claude thật trong test."""
    assert inspect.iscoroutinefunction(extract_with_claude)


@pytest.mark.parametrize(
    "body",
    [
        "Cargo arrived.\nMaria Lopez\nZeta Freight LLC\nTel: 555-010-2233",
        "Cargo arrived.\nWe will update you.",
    ],
    ids=["whole_email_repeats", "no_sign"],
)
def test_pending_blocks_none_for_repeated_content_mục_4_4(body: str) -> None:
    emails = [mail(i, sender=MARIA, body=body) for i in (1, 2, 3)]
    assert pending_blocks(emails, set()) == []

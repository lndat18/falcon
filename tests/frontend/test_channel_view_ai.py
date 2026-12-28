"""`build_channel_view` với nhóm AI (`ai_groups_spec.md` mục 1, 6, 7). Dữ liệu bịa hoàn toàn."""

from typing import Any

import pytest

from falcon.backend.shipments.ai_groups import AiGroup
from falcon.backend.shipments.models import EmailView
from falcon.backend.shipments.parties import Channel, PartyDirectory
from falcon.frontend.channel_view import ChannelView, build_channel_view

OPS = "ops@baylinkusa.com"
DIRECTORY = PartyDirectory(
    domains={"agency.example": Channel.AGENCY, "shipper.example": Channel.SHIPPER}
)


def _email(id_: int, to: list[str]) -> EmailView:
    return EmailView(
        id=id_,
        subject=f"subject {id_}",
        from_addr=OPS,
        to_addrs=to,
        cc_addrs=[],
        sent_at=None,
        body_text="body",
        attachments=[],
    )


KNOWN = _email(1, ["ken@agency.example"])
UNKNOWN_MAIL = _email(2, ["pat@nowhere.example"])
CONFLICT_MAIL = _email(3, ["ken@agency.example", "maria@shipper.example"])


def _ai(email_id: int, status: str, party: str | None, confidence: str | None) -> AiGroup:
    data: dict[str, Any] = {
        "email_id": email_id,
        "status": status,
        "party": party,
        "confidence": confidence,
        "reason": "vì vậy",
        "evidence": "body",
        "rules": [],
        "model": "haiku",
        "prompt_version": "v3.0",
        "rubric_version": "v001",
    }
    return AiGroup.model_validate(data)


def _tab_ids(view: ChannelView, key: str) -> list[int]:
    return [e.id for tab in view.tabs if tab.key == key for e in tab.emails]


@pytest.mark.parametrize(
    ("status", "confidence", "applied"),
    [
        ("classified", "high", True),
        ("classified", "medium", False),
        ("uncertain", "high", False),
        ("uncertain", "low", False),
        ("uncertain", None, False),
        ("error", None, False),
    ],
)
def test_applied_only_for_classified_high(
    status: str, confidence: str | None, applied: bool
) -> None:
    """Mục 6: `applied` là classified + high."""
    party = None if status == "error" else "agency"
    assert _ai(2, status, party, confidence).applied is applied


def test_attempts_defaults_to_one() -> None:
    """Mục 6."""
    assert _ai(2, "error", None, None).attempts == 1


def test_without_ai_nothing_changes() -> None:
    """Mục 6: `ai` mặc định `None`."""
    view = build_channel_view([KNOWN, UNKNOWN_MAIL, CONFLICT_MAIL], DIRECTORY)
    assert view.ai_by_email == {}
    assert view.channel_by_email == {1: "agency", 2: "unknown", 3: "conflict"}


@pytest.mark.parametrize("email", [UNKNOWN_MAIL, CONFLICT_MAIL])
@pytest.mark.parametrize("party", ["airline", "internal"])
def test_high_goes_into_group(email: EmailView, party: str) -> None:
    """Mục 1, 6: `high` vào thẳng nhóm, cả từ unknown lẫn conflict."""
    ai = _ai(email.id, "classified", party, "high")
    view = build_channel_view([email], DIRECTORY, {email.id: ai})
    assert view.channel_by_email == {email.id: party}
    assert view.ai_by_email == {email.id: ai}
    assert _tab_ids(view, party) == [email.id]
    assert _tab_ids(view, "unknown") == []
    assert _tab_ids(view, "conflict") == []


@pytest.mark.parametrize(("email", "key"), [(UNKNOWN_MAIL, "unknown"), (CONFLICT_MAIL, "conflict")])
@pytest.mark.parametrize(
    ("status", "party", "confidence"),
    [
        ("classified", "agency", "medium"),
        ("uncertain", "agency", "low"),
        ("uncertain", None, None),
    ],
)
def test_suggestion_stays_in_original_tab(
    email: EmailView, key: str, status: str, party: str | None, confidence: str | None
) -> None:
    """Mục 1, 6: `medium`/`uncertain` giữ ở Unknown/Conflict, vẫn có trong `ai_by_email`."""
    ai = _ai(email.id, status, party, confidence)
    view = build_channel_view([email], DIRECTORY, {email.id: ai})
    assert view.channel_by_email == {email.id: key}
    assert view.ai_by_email == {email.id: ai}
    assert _tab_ids(view, key) == [email.id]
    assert _tab_ids(view, "agency") == []


def test_error_row_is_ignored() -> None:
    """Mục 6: `ai_by_email` chỉ gồm dòng `classified`/`uncertain`."""
    view = build_channel_view([UNKNOWN_MAIL], DIRECTORY, {2: _ai(2, "error", None, None)})
    assert view.channel_by_email == {2: "unknown"}
    assert view.ai_by_email == {}


def test_stale_ai_row_ignored_when_code_groups() -> None:
    """Mục 7, 9: code gán được thì bỏ qua dòng AI có từ trước."""
    view = build_channel_view([KNOWN], DIRECTORY, {1: _ai(1, "classified", "airline", "high")})
    assert view.channel_by_email == {1: "agency"}
    assert view.ai_by_email == {}
    assert _tab_ids(view, "airline") == []

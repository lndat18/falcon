"""Test bỏ đích link và khuyến cáo, lời mời đánh giá của bên ngoài (cleaning_spec.md 4.1b, 4.3)."""

import pytest

from falcon.agent.cleaning.email_cleaner import strip_disclaimers, strip_link_targets
from falcon.agent.cleaning.parts import split_parts
from falcon.backend.shipments.models import EmailView


@pytest.mark.parametrize(
    "target",
    [
        "<http://www.zeta.example/rates>",
        "<https://www.zeta.example/a?u=1&d=2>",
        "<mailto:ops@zeta.example>",
    ],
    ids=["http", "https", "mailto"],
)
def test_strip_link_targets_removes_target_keeps_label_mục_4_1b(target: str) -> None:
    assert strip_link_targets(f"Click here{target} today") == "Click here today"


@pytest.mark.parametrize(
    "target",
    [
        "<https://links.zeta.example/v2/url?u=https-3A__zeta\n.example_review&d=abc&e=>",
        "<mailto:ops@zeta\n.example>",
    ],
    ids=["https", "mailto"],
)
def test_strip_link_targets_handles_wrapped_link_mục_4_1b(target: str) -> None:
    assert strip_link_targets(f"Click here{target}\nPallet 1") == "Click here\nPallet 1"


def test_strip_link_targets_removes_every_link_mục_4_1b() -> None:
    body = "Site<https://zeta.example> or mail<mailto:ops@zeta.example> us"
    assert strip_link_targets(body) == "Site or mail us"


@pytest.mark.parametrize(
    "body",
    [
        "Track it at https://zeta.example/track/123 please",
        "http://zeta.example",
        "From: Ann <ann@zeta.example>",
        "Weight < 500 lbs and > 200 lbs",
    ],
    ids=["bare_https", "bare_http", "address", "comparison"],
)
def test_strip_link_targets_keeps_non_targets_mục_4_1b(body: str) -> None:
    assert strip_link_targets(body) == body


def test_split_parts_strips_link_targets_mục_4_1b() -> None:
    email = EmailView(
        id=1,
        subject="AE-1",
        from_addr="ann@zeta.example",
        to_addrs=["ops@baylinkusa.com"],
        cc_addrs=[],
        sent_at=None,
        body_text=(
            "See the portal<https://zeta.example/a\nbcd> for Pallet 1.\n\n"
            "On Mon, Dec 7, 2026 at 3:00 PM Bob <bob@zeta.example> wrote:\nold text"
        ),
        attachments=[],
    )

    (parts,) = split_parts([email])

    assert parts.new.strip() == "See the portal for Pallet 1."
    assert "old text" in parts.quoted


@pytest.mark.parametrize(
    "opening",
    [
        "The information contained in this email message is intended for the named recipient.",
        "The information contained in this e-mail is privileged.",
        "Has anyone from Zeta Freight impressed you with great service today?",
        "*** All services and transactions are subject to our standard terms.",
        "*All services and transactions are subject to our standard terms.",
    ],
    ids=["info_email", "info_e_mail", "review_invite", "stars_space", "star"],
)
def test_strip_disclaimers_removes_external_boilerplate_mục_4_3(opening: str) -> None:
    body = (
        f"Pallet count is 3.\n\n{opening}\nSECOND-LINE of the same paragraph.\n\n"
        "Cargo ships Friday."
    )

    result = strip_disclaimers(body)

    assert opening.lstrip("* ") not in result
    assert "SECOND-LINE" not in result
    assert "Pallet count is 3." in result
    assert "Cargo ships Friday." in result


@pytest.mark.parametrize(
    "footer",
    [
        "Any shipments destined to the following countries are subject to extra screening:\n"
        "SECOND-LINE Freedonia, Sylvania.",
        "Member of Zeta Global Logistics Network since 2010",
        "Member of the Example Cargo Network (ECN)",
    ],
    ids=["countries", "network", "network_suffix"],
)
def test_strip_disclaimers_removes_advert_footer_mục_4_3(footer: str) -> None:
    body = f"Pallet count is 3.\n\n{footer}\n\nCargo ships Friday."

    result = strip_disclaimers(body)

    assert footer.split("\n")[0] not in result
    assert "SECOND-LINE" not in result
    assert "Pallet count is 3." in result
    assert "Cargo ships Friday." in result


@pytest.mark.parametrize(
    "body",
    [
        "Zeta Freight holiday schedule:\nDec 24 - closing at noon\nDec 25 - closed",
        "Please note our warehouse will be closed on January 1 for New Year.",
        "The information you sent for this shipment is correct.",
        "Has anyone picked up the cargo?",
        "*** Pickup must be done before 3 PM.",
        "Any shipments ready today can be picked up.",
        "Member of our team will collect the cargo.",
    ],
    ids=[
        "holiday_list",
        "holiday_notice",
        "information",
        "has_anyone",
        "stars_content",
        "any_shipments",
        "member_of_team",
    ],
)
def test_strip_disclaimers_keeps_holidays_and_content_mục_4_3(body: str) -> None:
    assert strip_disclaimers(body) == body

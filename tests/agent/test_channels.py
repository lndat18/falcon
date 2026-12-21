"""Test gán nhóm cho từng email (`group_email`) theo From/To/Cc."""

from datetime import UTC, datetime
from pathlib import Path

from falcon.backend.shipments import EmailView
from falcon.backend.shipments.parties import (
    Channel,
    Direction,
    GroupStatus,
    PartyDirectory,
    group_email,
    load_party_directory,
)

DIRECTORY = PartyDirectory(
    domains={
        "baylinkusa.com": Channel.INTERNAL,
        "acmegroup.com": Channel.SHIPPER,
        "agencyco.example": Channel.AGENCY,
        "atc-aviation.com": Channel.AIRLINE,
        "fastlane.example": Channel.TRUCKER,
    },
    addresses={"alex@gmail.com": Channel.INTERNAL},
)


def _email(
    sender: str,
    to: list[str],
    cc: list[str] | None = None,
    body: str = "",
    names: tuple[list[str], list[str]] = ([], []),
) -> EmailView:
    return EmailView(
        to_names=names[0],
        cc_names=names[1],
        id=1,
        subject="s",
        from_addr=sender,
        to_addrs=to,
        cc_addrs=cc or [],
        sent_at=datetime(2026, 12, 7, tzinfo=UTC),
        body_text=body,
        attachments=[],
    )


def test_no_external_and_no_unknown_is_internal() -> None:
    result = group_email(_email("a@baylinkusa.com", ["b@baylinkusa.com"]), DIRECTORY)
    assert (result.group, result.status) == (Channel.INTERNAL, GroupStatus.OK)
    assert result.external_channels == [] and result.unknown_addresses == []


def test_no_known_external_but_unknown_address_is_unknown() -> None:
    result = group_email(_email("a@baylinkusa.com", ["New@Stranger.com"]), DIRECTORY)
    assert (result.group, result.status) == (None, GroupStatus.UNKNOWN)
    assert result.unknown_addresses == ["new@stranger.com"]


def test_known_to_decides_group_and_still_lists_unknown() -> None:
    to = ["laura@acmegroup.com", "who@stranger.com"]
    result = group_email(_email("a@baylinkusa.com", to), DIRECTORY)
    assert (result.group, result.status) == (Channel.SHIPPER, GroupStatus.OK)
    assert result.external_channels == [Channel.SHIPPER]
    assert result.unknown_addresses == ["who@stranger.com"]


def test_two_external_kinds_tied_is_conflict() -> None:
    to = ["laura@acmegroup.com", "nina@agencyco.example"]
    result = group_email(_email("a@baylinkusa.com", to), DIRECTORY)
    assert (result.group, result.status) == (None, GroupStatus.CONFLICT)
    assert result.external_channels == [Channel.AGENCY, Channel.SHIPPER]


def test_to_decides_when_cc_has_another_kind() -> None:
    email = _email("a@baylinkusa.com", ["laura@acmegroup.com"], cc=["pricing@agencyco.example"])
    result = group_email(email, DIRECTORY)
    assert (result.group, result.status) == (Channel.SHIPPER, GroupStatus.OK)
    assert result.external_channels == [Channel.AGENCY, Channel.SHIPPER]


def test_majority_in_to_wins() -> None:
    to = ["laura@acmegroup.com", "tom@acmegroup.com", "nina@agencyco.example"]
    result = group_email(_email("a@baylinkusa.com", to), DIRECTORY)
    assert (result.group, result.status) == (Channel.SHIPPER, GroupStatus.OK)


def test_external_sender_decides_over_recipients() -> None:
    email = _email("nina@agencyco.example", ["a@baylinkusa.com"], cc=["laura@acmegroup.com"])
    assert group_email(email, DIRECTORY).group is Channel.AGENCY


def test_cc_decides_when_sender_and_to_are_baylink() -> None:
    email = _email("a@baylinkusa.com", ["b@baylinkusa.com"], cc=["laura@acmegroup.com"])
    assert group_email(email, DIRECTORY).group is Channel.SHIPPER


def test_unknown_in_to_does_not_fall_through_to_cc() -> None:
    email = _email("a@baylinkusa.com", ["who@stranger.com"], cc=["laura@acmegroup.com"])
    result = group_email(email, DIRECTORY)
    assert (result.group, result.status) == (None, GroupStatus.UNKNOWN)
    assert result.unknown_addresses == ["who@stranger.com"]


def test_greeting_breaks_tie_between_kinds() -> None:
    to = ["laura@acmegroup.com", "nina@agencyco.example"]
    names: tuple[list[str], list[str]] = (["Laura Bennett", "Nina Torres"], [])
    email = _email("a@baylinkusa.com", to, body="Dear Laura,\n\nPlease pick up.", names=names)
    assert group_email(email, DIRECTORY).group is Channel.SHIPPER


def test_greeting_survives_typo_and_beats_cc() -> None:
    names = (["Laura Bennett"], ["Nina Torres"])
    email = _email(
        "alex@gmail.com",
        ["laura@acmegroup.com"],
        cc=["nina@agencyco.example"],
        body="Dear Luara,\nOur NI will arrange the pick up",
        names=names,
    )
    assert group_email(email, DIRECTORY).group is Channel.SHIPPER


def test_greeting_to_cc_person_outweighs_to() -> None:
    names = (["Laura Bennett"], ["Nina Torres"])
    email = _email(
        "a@baylinkusa.com",
        ["laura@acmegroup.com"],
        cc=["nina@agencyco.example"],
        body="Hi Nina,\nPlease see debit note.",
        names=names,
    )
    assert group_email(email, DIRECTORY).group is Channel.AGENCY


def test_generic_or_unmatched_greeting_is_ignored() -> None:
    names: tuple[list[str], list[str]] = (["Laura Bennett", "Nina Torres"], [])
    to = ["laura@acmegroup.com", "nina@agencyco.example"]
    for body in ("Hi all,\nhello", "Dear Priya,\nhello", "no greeting here"):
        email = _email("a@baylinkusa.com", to, body=body, names=names)
        assert group_email(email, DIRECTORY).status is GroupStatus.CONFLICT


def test_greeting_baylink_person_gives_no_points() -> None:
    names = (["Sam Lee"], ["Nina Torres"])
    email = _email(
        "a@baylinkusa.com",
        ["sam@baylinkusa.com"],
        cc=["nina@agencyco.example"],
        body="Hi Sam,\nFYI",
        names=names,
    )
    assert group_email(email, DIRECTORY).group is Channel.AGENCY


def test_cc_counts() -> None:
    email = _email("a@baylinkusa.com", ["b@baylinkusa.com"], cc=["x@agencyco.example"])
    assert group_email(email, DIRECTORY).group is Channel.AGENCY


def test_cc_unknown_address_is_reported() -> None:
    email = _email("a@baylinkusa.com", ["b@baylinkusa.com"], cc=["x@stranger.com"])
    assert group_email(email, DIRECTORY).status is GroupStatus.UNKNOWN


def test_external_sender_decides_group_and_direction_in() -> None:
    result = group_email(_email("nina@agencyco.example", ["ab01@baylinkusa.com"]), DIRECTORY)
    assert (result.group, result.direction) == (Channel.AGENCY, Direction.IN)


def test_outbound_direction_when_sender_is_baylink() -> None:
    result = group_email(_email("ann@baylinkusa.com", ["laura@acmegroup.com"]), DIRECTORY)
    assert (result.group, result.direction) == (Channel.SHIPPER, Direction.OUT)


def test_baylink_by_directory_address_beats_public_domain() -> None:
    result = group_email(_email("alex@gmail.com", ["b@baylinkusa.com"]), DIRECTORY)
    assert (result.group, result.direction) == (Channel.INTERNAL, Direction.OUT)


def test_baylink_domain_counts_as_baylink_even_if_directory_is_empty() -> None:
    result = group_email(_email("a@baylinkusa.com", ["b@baylinkusa.com"]), PartyDirectory())
    assert (result.group, result.direction) == (Channel.INTERNAL, Direction.OUT)


def test_trucker_group() -> None:
    result = group_email(_email("ann@baylinkusa.com", ["dispatch@fastlane.example"]), DIRECTORY)
    assert result.group is Channel.TRUCKER


def test_forward_follows_header_not_content() -> None:
    body = "---------- Forwarded message ----------\nFrom: laura@acmegroup.com\nPICK UP REQUEST"
    email = _email("ann@baylinkusa.com", ["nina@agencyco.example"], body=body)
    assert group_email(email, DIRECTORY).group is Channel.AGENCY


def test_subdomain_matches_domain() -> None:
    assert DIRECTORY.channel_of("x@mail.acmegroup.com") is Channel.SHIPPER


def test_load_party_directory(tmp_path: Path) -> None:
    file = tmp_path / "parties.toml"
    file.write_text('[trucker]\ndomains = ["A.com"]\naddresses = ["Bob@x.com"]\n')
    directory = load_party_directory(file)
    assert directory.channel_of("z@a.com") is Channel.TRUCKER
    assert directory.channel_of("bob@X.com") is Channel.TRUCKER


def test_missing_file_gives_empty_directory(tmp_path: Path) -> None:
    assert load_party_directory(tmp_path / "none.toml").channel_of("a@b.com") is None

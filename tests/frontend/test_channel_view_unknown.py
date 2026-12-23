"""`ChannelView.unknown_by_email` (`parties_edit_spec.md` mục 4, 6)."""

from falcon.backend.shipments.models import EmailView
from falcon.backend.shipments.parties import Channel, PartyDirectory
from falcon.frontend.channel_view import build_channel_view


def _email(id_: int, from_addr: str, to: list[str], cc: list[str] | None = None) -> EmailView:
    return EmailView(
        id=id_,
        subject="s",
        from_addr=from_addr,
        to_addrs=to,
        cc_addrs=cc or [],
        sent_at=None,
        body_text="Hi all",
        attachments=[],
    )


DIRECTORY = PartyDirectory(domains={"known.example": Channel.AGENCY})


def test_unknown_by_email_lists_unknown_addresses() -> None:
    view = build_channel_view(
        [_email(1, "ops@baylinkusa.com", ["a@one.example"], ["b@two.example"])], DIRECTORY
    )
    assert sorted(view.unknown_by_email[1]) == ["a@one.example", "b@two.example"]


def test_unknown_by_email_omits_emails_without_unknown() -> None:
    view = build_channel_view(
        [
            _email(1, "ops@baylinkusa.com", ["a@known.example"]),
            _email(2, "ops@baylinkusa.com", ["x@baylinkusa.com"]),
            _email(3, "ops@baylinkusa.com", ["a@one.example"]),
        ],
        DIRECTORY,
    )
    assert 1 not in view.unknown_by_email
    assert 2 not in view.unknown_by_email
    assert view.unknown_by_email[3] == ["a@one.example"]


def test_unknown_by_email_empty_without_emails() -> None:
    assert build_channel_view([], DIRECTORY).unknown_by_email == {}

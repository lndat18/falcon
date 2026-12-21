"""Test ghép thread, báo cáo và tích hợp vào build_extraction_input (nhóm theo từng email)."""

from datetime import UTC, datetime

from falcon.agent.extraction import build_extraction_input
from falcon.backend.shipments import EmailView, ShipmentDetail
from falcon.backend.shipments.parties import Channel, Direction, PartyDirectory, group_email
from falcon.backend.shipments.threads import format_thread_report, group_threads

DIRECTORY = PartyDirectory(
    domains={
        "baylink.example": Channel.INTERNAL,
        "shipper.example": Channel.SHIPPER,
        "agency.example": Channel.AGENCY,
    }
)
ANN = "ann@baylink.example"
BOB = "bob@baylink.example"
MARIA = "maria@shipper.example"
KEN = "ken@agency.example"


def _mail(
    email_id: int,
    hour: int,
    sender: str,
    to: list[str],
    message_id: str | None = None,
    refs: list[str] | None = None,
    in_reply_to: str | None = "",
    cc: list[str] | None = None,
    subject: str = "AE-1 pickup",
) -> EmailView:
    return EmailView(
        id=email_id,
        subject=subject,
        from_addr=sender,
        to_addrs=to,
        cc_addrs=cc or [],
        sent_at=datetime(2026, 11, 2, hour, tzinfo=UTC),
        body_text="BODY-SECRET",
        attachments=[],
        message_id=f"<m{email_id}@x>" if message_id is None else message_id,
        in_reply_to=in_reply_to,
        reference_ids=refs,
    )


def _shipper_thread() -> list[EmailView]:
    return [
        _mail(1, 9, ANN, [MARIA]),
        _mail(2, 10, MARIA, [ANN], refs=["<m1@x>"], in_reply_to="<m1@x>"),
        _mail(3, 11, ANN, [MARIA], refs=["<m1@x>", "<m2@x>"], in_reply_to="<m2@x>"),
    ]


def test_normal_thread() -> None:
    threads = group_threads(_shipper_thread())
    assert len(threads) == 1
    thread = threads[0]
    assert (thread.index, thread.root.id, thread.root_in_db) == (1, 1, True)
    assert [e.id for e in thread.emails] == [1, 2, 3]


def test_reply_all_dropping_shipper_changes_group_of_that_email_only() -> None:
    emails = [
        *_shipper_thread(),
        _mail(4, 12, ANN, [BOB], refs=["<m1@x>"], in_reply_to="<m3@x>", cc=[BOB]),
    ]
    threads = group_threads(emails)
    assert len(threads) == 1
    groups = [group_email(e, DIRECTORY).group for e in threads[0].emails]
    assert groups == [Channel.SHIPPER] * 3 + [Channel.INTERNAL]


def test_adding_internal_person_does_not_change_group() -> None:
    email = _mail(4, 12, ANN, [MARIA, BOB], refs=["<m1@x>"])
    assert group_email(email, DIRECTORY).group is Channel.SHIPPER


def test_missing_root_uses_earliest_email() -> None:
    emails = [
        _mail(5, 11, MARIA, [ANN], refs=["<gone@x>"]),
        _mail(6, 10, ANN, [MARIA], refs=["<gone@x>"]),
    ]
    threads = group_threads(emails)
    assert len(threads) == 1
    assert (threads[0].root_in_db, threads[0].root.id) == (False, 6)


def test_emails_without_headers_are_separate_threads() -> None:
    emails = [
        _mail(1, 9, ANN, [MARIA], refs=None, in_reply_to=None),
        _mail(2, 10, ANN, [KEN], refs=[], in_reply_to=""),
        _mail(3, 11, ANN, [MARIA], message_id="", refs=None),
        _mail(4, 12, ANN, [KEN], message_id=""),
    ]
    threads = group_threads(emails)
    assert len(threads) == 4
    assert [t.key for t in threads][2:] == ["id:3", "id:4"]


def test_parallel_threads_indexed_by_root_time() -> None:
    emails = [
        _mail(1, 9, ANN, [KEN]),
        _mail(2, 10, ANN, [MARIA]),
        _mail(3, 11, MARIA, [ANN], refs=["<m2@x>"]),
        _mail(4, 12, KEN, [ANN], refs=["<m1@x>"]),
    ]
    threads = group_threads(emails)
    assert [(t.index, [e.id for e in t.emails]) for t in threads] == [(1, [1, 4]), (2, [2, 3])]
    assert sum(len(t.emails) for t in threads) == len(emails)


def test_in_reply_to_only_follows_chain_to_root() -> None:
    emails = [
        _mail(1, 9, ANN, [MARIA]),
        _mail(2, 10, MARIA, [ANN], in_reply_to="<m1@x>", refs=[]),
        _mail(3, 11, ANN, [BOB], in_reply_to="<m2@x>", refs=[]),
    ]
    threads = group_threads(emails)
    assert len(threads) == 1 and threads[0].root.id == 1


def test_cyclic_headers_do_not_hang() -> None:
    emails = [
        _mail(1, 9, ANN, [MARIA], in_reply_to="<m2@x>"),
        _mail(2, 10, MARIA, [ANN], in_reply_to="<m1@x>"),
        _mail(3, 11, ANN, [MARIA], in_reply_to="<m3@x>"),
    ]
    threads = group_threads(emails)
    assert sum(len(t.emails) for t in threads) == 3
    assert len(threads) == 2


def test_direction_is_per_email() -> None:
    threads = group_threads(_shipper_thread())
    directions = [group_email(e, DIRECTORY).direction for e in threads[0].emails]
    assert directions == [Direction.OUT, Direction.IN, Direction.OUT]


def test_build_extraction_input_groups_each_email() -> None:
    emails = [
        *_shipper_thread(),
        _mail(4, 12, ANN, [BOB], refs=["<m1@x>"], in_reply_to="<m3@x>"),
    ]
    result = build_extraction_input(ShipmentDetail(code="AE-1", emails=emails), parties=DIRECTORY)
    assert [e.channel for e in result.emails] == [Channel.SHIPPER] * 3 + [Channel.INTERNAL]
    assert result.emails[3].direction is Direction.OUT
    rendered = result.render()
    assert 'thread="1" channel="shipper"' in rendered
    assert 'thread="1" channel="internal"' in rendered
    assert '<thread index="1" root_email="1" emails="4"/>' in rendered
    assert rendered.index("<thread ") < rendered.index("<email ")
    assert [e.id for e in result.emails] == [1, 2, 3, 4]


def test_report_contents_and_no_body() -> None:
    emails = [
        *_shipper_thread(),
        _mail(7, 13, "ops@new.example", [ANN], refs=None, in_reply_to=None),
    ]
    report = format_thread_report("AE-1", group_threads(emails), DIRECTORY)
    assert report.startswith("AE-1: 2 thread, 4 email")
    assert "[1] 3 email" in report
    assert "[2] 1 email" in report
    assert "#1 2026-11-02 09:00  [shipper]  ann@baylink.example -> maria@shipper.example" in report
    assert "#2 2026-11-02 10:00  [shipper]  maria@shipper.example -> ann@baylink.example" in report
    assert "#7 2026-11-02 13:00  [unknown]" in report
    assert "Địa chỉ chưa có trong parties.toml: ops@new.example" in report
    assert "Cảnh báo: 2 email chưa có header thread" in report
    assert "BODY-SECRET" not in report


def test_report_marks_missing_root_and_no_warning_when_backfilled() -> None:
    emails = [_mail(5, 10, MARIA, [ANN], refs=["<gone@x>"])]
    report = format_thread_report("AE-1", group_threads(emails), DIRECTORY)
    assert "không có trong DB" in report
    assert "Cảnh báo" not in report

from datetime import UTC, date, datetime, timedelta

import pytest

from falcon.backend.shipments.models import AttachmentInfo, EmailView, SyncStatus
from falcon.frontend.formatting import (
    MailTone,
    contacts,
    describe_sync,
    email_document,
    file_attachments,
    file_extension,
    format_datetime,
    format_full_datetime,
    format_row_time,
    format_size,
    group_emails_by_day,
    stale_after,
)


def test_format_datetime_uses_local_timezone() -> None:
    value = datetime(2026, 9, 11, 3, 5, tzinfo=UTC)
    assert format_datetime(value) == value.astimezone().strftime("%d/%m/%Y %H:%M")
    assert format_datetime(None) == "—"


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (0, "0 B"),
        (1023, "1023 B"),
        (1536, "1.5 KB"),
        (5 * 1024**2, "5.0 MB"),
        (3 * 1024**4, "3072.0 GB"),
    ],
)
def test_format_size(size: int, expected: str) -> None:
    assert format_size(size) == expected


def test_email_document_rewrites_known_cid_only() -> None:
    image = AttachmentInfo(
        id=9, filename="", content_type="image/png", size_bytes=1, content_id="logo@x"
    )
    html = (
        '<img src="cid:logo%40x"><td background=cid:logo@x></td>'
        '<img src="cid:missing"><p>cid:logo@x</p>'
    )

    document = email_document(html, [image], "http://host/inline/", "gray")

    assert "img-src data: https: http://host/inline/" in document
    assert '<img src="http://host/inline/9">' in document
    assert "<td background=http://host/inline/9>" in document
    assert '<img src="cid:missing"><p>cid:logo@x</p>' in document


def test_email_document_allows_https_images_without_referrer_override() -> None:
    html = (
        '<META name="referrer" content="unsafe-url">'
        '<img referrerPolicy="unsafe-url" src="https://x.test/a.png">'
    )

    document = email_document(html, [], "http://host/inline/", "gray")

    assert "default-src 'none'" in document
    assert '<meta name="referrer" content="no-referrer">' in document
    assert '<x-META name="referrer"' in document
    assert '<img data-referrerPolicy="unsafe-url" src="https://x.test/a.png">' in document


@pytest.mark.parametrize(("tone", "color"), [("gray", "#eef2f2"), ("blue", "#dcebff")])
def test_email_document_colors_quoted_headers(tone: MailTone, color: str) -> None:
    document = email_document("<p>x</p>", [], "http://host/inline/", tone)

    assert f"{{background:{color}!important}}" in document
    assert '[style*="background: rgb(239, 239, 239)" i]' in document
    assert 'div[style*="border-top:solid #e1e1e1" i]' in document


def test_format_full_datetime() -> None:
    value = datetime(2026, 11, 30, 12, 0).astimezone()
    assert format_full_datetime(value) == "Monday, 30 November 2026 (Mon) 12:00"
    assert format_full_datetime(None) == "—"


def test_contacts_falls_back_to_local_part_and_keeps_every_address() -> None:
    assert contacts(["a@x.com", "b@x.com"], ["Ann"]) == [("Ann", "a@x.com"), ("b", "b@x.com")]
    assert contacts([], []) == []


def test_file_attachments_hides_only_images_shown_in_body() -> None:
    def item(i: int, content_type: str, content_id: str) -> AttachmentInfo:
        return AttachmentInfo(
            id=i, filename="f", content_type=content_type, size_bytes=1, content_id=content_id
        )

    shown = item(1, "image/png", "logo")
    unused = item(2, "image/png", "other")
    pdf = item(3, "application/pdf", "doc")
    html = '<img src="cid:logo"><a href="x">cid:other</a><img src="cid:doc">'

    assert file_attachments(html, [shown, unused, pdf]) == [unused, pdf]
    assert file_attachments("", [shown]) == [shown]


@pytest.mark.parametrize(
    ("filename", "expected"),
    [("SED.PDF", "pdf"), ("a.b.xlsx", "xlsx"), ("noext", ""), ("a.", ""), ('x.p"f', "")],
)
def test_file_extension(filename: str, expected: str) -> None:
    assert file_extension(filename) == expected


NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
LIMIT = timedelta(minutes=15)


def _status(minutes_ago: int | None, error: str = "") -> SyncStatus:
    success = None if minutes_ago is None else NOW - timedelta(minutes=minutes_ago)
    return SyncStatus(last_attempt_at=NOW, last_success_at=success, last_error=error)


@pytest.mark.parametrize(
    ("status", "text", "stale"),
    [
        (None, "Not synced yet", True),
        (_status(None, "TimeoutError"), "Not synced yet", True),
        (_status(0), "Synced just now", False),
        (_status(5), "Synced 5 min ago", False),
        (_status(16), "Synced 16 min ago", True),
        (_status(3 * 60), "Synced 3 h ago", True),
        (_status(3 * 24 * 60), "Synced 3 days ago", True),
        (_status(2, "INBOX: cannot open"), "Synced 2 min ago", True),
    ],
)
def test_describe_sync(status: SyncStatus | None, text: str, stale: bool) -> None:
    badge = describe_sync(status, NOW, LIMIT)
    assert (badge.text, badge.stale) == (text, stale)


def test_describe_sync_shows_last_error() -> None:
    assert (
        describe_sync(_status(2, "TimeoutError"), NOW, LIMIT).detail == "Last error: TimeoutError"
    )


def test_stale_after_is_at_least_15_minutes() -> None:
    assert stale_after(60) == timedelta(minutes=15)
    assert stale_after(600) == timedelta(minutes=30)


def _email(email_id: int, sent_at: datetime | None) -> EmailView:
    return EmailView(
        id=email_id,
        subject="s",
        from_addr="a@x.com",
        to_addrs=[],
        cc_addrs=[],
        sent_at=sent_at,
        body_text="",
        attachments=[],
    )


def _local(year: int, month: int, day: int, hour: int = 12) -> datetime:
    return datetime(year, month, day, hour).astimezone()


def test_group_emails_by_day_labels_and_order() -> None:
    today = date(2026, 12, 2)
    emails = [
        _email(1, _local(2026, 12, 2, 9)),
        _email(2, _local(2026, 12, 2, 8)),
        _email(3, _local(2026, 12, 1)),
        _email(4, _local(2026, 11, 30)),
        _email(5, None),
    ]

    groups = group_emails_by_day(emails, today)

    assert [g.label for g in groups] == [
        "Today (2 messages)",
        "Yesterday (1 message)",
        "30/11/2026 (1 message)",
        "No date (1 message)",
    ]
    assert [e.id for e in groups[0].emails] == [1, 2]


def test_group_emails_by_day_empty() -> None:
    assert group_emails_by_day([], date(2026, 12, 2)) == []


def test_format_row_time() -> None:
    today = date(2026, 12, 2)
    assert format_row_time(_local(2026, 12, 2, 9), today) == "09:00"
    assert format_row_time(_local(2026, 12, 1, 15), today) == "15:00"
    assert format_row_time(_local(2026, 11, 30), today) == "30/11/2026"
    assert format_row_time(None, today) == "—"

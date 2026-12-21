"""Test tách thư cũ trích dẫn và bỏ chữ ký lặp lại."""

import pytest

from falcon.agent.extraction.email_cleaner import (
    find_repeated_lines,
    normalize_line,
    split_reply,
    strip_trailing_repeats,
)


@pytest.mark.parametrize(
    "marker",
    [
        "-----Original Message-----",
        "________________________________\nFrom: Ann <a@x.com>\nSent: Monday\nTo: b@x.com",
        "From: Ann <a@x.com>\nSent: Monday\nTo: b@x.com\nSubject: Re: AE-1",
        "On Mon, Dec 7, 2026 at 3:00 PM Ann <a@x.com> wrote:",
        "On Mon, Dec 7, 2026 at 3:00 PM Ann Nguyen\n<a@x.com> wrote:",
        "> dòng trích dẫn",
    ],
)
def test_split_reply_cuts_at_quote_marker(marker: str) -> None:
    new, quoted = split_reply(f"Weight 652 lbs\n\n{marker}\nthư cũ")
    assert new.strip() == "Weight 652 lbs"
    assert "thư cũ" in quoted


def test_split_reply_keeps_from_word_without_header_fields() -> None:
    body = "From: the dock side we have 2 doors\nThanks"
    assert split_reply(body) == (body, "")


def test_split_reply_without_quote_returns_whole_body() -> None:
    assert split_reply("chỉ có thư mới") == ("chỉ có thư mới", "")


def test_normalize_line_drops_quote_prefix_and_nbsp() -> None:
    assert normalize_line(">> KAAPI\xa0SO   199926 ") == "KAAPI SO 199926"


def test_find_repeated_lines_counts_distinct_emails() -> None:
    bodies = ["a\nThanks,\nAnn", "b\nThanks,\nAnn", "c\nThanks,\nAnn\nAnn"]
    assert find_repeated_lines(bodies, min_repeats=3) == {"Thanks,", "Ann"}
    assert find_repeated_lines(bodies, min_repeats=4) == set()


def test_strip_trailing_repeats_only_removes_signature_block() -> None:
    repeated = {"Pallet # 1", "Ann", "Tel: 123"}
    body = "Pallet # 1\n652 lbs\n\nAnn\nTel: 123\n\n"
    assert strip_trailing_repeats(body, repeated) == "Pallet # 1\n652 lbs"


def test_strip_trailing_repeats_can_empty_body() -> None:
    assert strip_trailing_repeats("Ann\nTel: 123", {"Ann", "Tel: 123"}) == ""


def test_is_header_line() -> None:
    from falcon.agent.extraction.email_cleaner import is_header_line

    assert is_header_line("> Subject: Re: AE-1")
    assert is_header_line("CC: SERAPHINE VN; lm03")
    assert not is_header_line("Total weight: 652 lbs")

"""Test tách thư cũ trích dẫn và bỏ chữ ký lặp lại."""

import pytest

from falcon.agent.cleaning.email_cleaner import (
    find_repeated_lines,
    normalize_line,
    split_reply,
    strip_disclaimers,
    strip_media_refs,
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
    from falcon.agent.cleaning.email_cleaner import is_header_line

    assert is_header_line("> Subject: Re: AE-1")
    assert is_header_line("CC: SERAPHINE VN; lm03")
    assert not is_header_line("Total weight: 652 lbs")


# --- cleaning_spec.md mục 4.1-4.3 ---


def test_strip_media_refs_removes_image_codes_mục_4_1() -> None:
    body = (
        "Hello [cid:image001.png@01DB0000.11112222] team\n"
        "  [cid:logo.jpg@abc]  \n"
        "Bye[image: company logo]\n"
    )
    result = strip_media_refs(body)
    assert "[cid:" not in result
    assert "[image:" not in result
    lines = [line.strip() for line in result.splitlines()]
    assert " ".join(lines[0].split()) == "Hello team"
    assert lines[1:3] == ["", "Bye"]


def test_strip_media_refs_keeps_other_brackets_mục_4_1() -> None:
    body = "Ref [PO 123] and [urgent]"
    assert strip_media_refs(body) == body


WEBMAIL = (
    "Sender: Ann <ann@zeta.example>\nSend Time: 2026-12-07 10:00\n"
    "Receiver: ops@baylinkusa.com\nSubject: AE-1\n\nold text"
)


def test_split_reply_cuts_webmail_quote_mục_4_2() -> None:
    new, quoted = split_reply(f"Weight 652 lbs\n\n{WEBMAIL}")
    assert new.strip() == "Weight 652 lbs"
    assert quoted.startswith("Sender:")
    assert "old text" in quoted


@pytest.mark.parametrize(("gap", "cut"), [(4, True), (5, False)])
def test_split_reply_webmail_send_time_within_five_lines_mục_4_2(gap: int, cut: bool) -> None:
    filler = "".join(f"line {i}\n" for i in range(gap))
    body = f"new\nSender: Ann\n{filler}Send Time: Monday\nrest"
    assert bool(split_reply(body)[1]) is cut


def test_split_reply_sender_without_send_time_is_content_mục_4_2() -> None:
    body = "Sender: our warehouse team\nSubject: nothing else"
    assert split_reply(body) == (body, "")


@pytest.mark.parametrize(
    "opening",
    [
        "Zeta Freight has no intention to change our bank accounts.",
        "All services and transactions are subject to our standard terms.",
        "This e-mail and any attachments are confidential.",
        "This email is strictly confidential.",
        "CONFIDENTIALITY NOTICE: private message.",
    ],
)
def test_strip_disclaimers_removes_known_paragraph_mục_4_3(opening: str) -> None:
    body = (
        f"Pallet count is 3.\n\n{opening}\nSECOND-LINE of the same paragraph.\n\n"
        "Cargo ships Friday."
    )
    result = strip_disclaimers(body)
    assert opening not in result
    assert "SECOND-LINE" not in result
    assert "Pallet count is 3." in result
    assert "Cargo ships Friday." in result


def test_strip_disclaimers_paragraph_ends_at_rule_line_mục_4_3() -> None:
    body = "CONFIDENTIALITY NOTICE: private.\nMore notice.\n**********\nCargo ships Friday."
    assert strip_disclaimers(body).strip() == "Cargo ships Friday."


@pytest.mark.parametrize("rule", ["**********", "----------", "=========="])
def test_strip_disclaimers_removes_rule_lines_mục_4_3(rule: str) -> None:
    result = strip_disclaimers(f"Pallet 1\n{rule}\nPallet 2")
    assert rule not in result
    assert "Pallet 1" in result
    assert "Pallet 2" in result


def test_strip_disclaimers_keeps_ordinary_text_mục_4_3() -> None:
    body = "Rates are subject to change.\n\nPlease keep this quote confidential.\n- item A"
    assert strip_disclaimers(body) == body


# --- lỗi gặp trên mẫu thật (cleaning_spec.md mục 4.2, 4.3) ---


@pytest.mark.parametrize(
    "marker",
    [
        "-------- Original Message --------From: a@x.example",
        "-----Original Message-----From: a@x.example",
    ],
)
def test_split_reply_cuts_marker_glued_to_text_mục_4_2(marker: str) -> None:
    new, quoted = split_reply(f"Weight 652 lbs\n\n{marker}\nold text")
    assert new.strip() == "Weight 652 lbs"
    assert quoted.startswith(marker)
    assert "old text" in quoted


@pytest.mark.parametrize(
    "opening",
    [
        "Our office will be closed on Friday, December 25, 2026 in observance of Christmas Day.",
        "***We highly recommend you/your customer to purchase cargo insurance for this shipment.",
        "We highly recommend you/your customer to purchase cargo insurance.",
    ],
    ids=["holiday", "insurance_stars", "insurance"],
)
def test_strip_disclaimers_removes_repeated_notices_mục_4_3(opening: str) -> None:
    body = (
        f"Pallet count is 3.\n\n{opening}\nSECOND-LINE of the same notice.\n\nCargo ships Friday."
    )
    result = strip_disclaimers(body)
    assert opening not in result
    assert "SECOND-LINE" not in result
    assert "Pallet count is 3." in result
    assert "Cargo ships Friday." in result


def test_strip_disclaimers_keeps_real_closing_message_mục_4_3() -> None:
    body = "Our office will be closed tomorrow, please pick up today."
    assert strip_disclaimers(body) == body


# --- cleaning_spec.md mục 4.2: hai chấm kiểu Trung "：" (U+FF1A) trong header thư trích dẫn ---


@pytest.mark.parametrize(
    "header",
    [
        "From： Ann <a@x.example>\nSent： Monday\nTo： b@x.example\nSubject： Re: AE-1",
        "From：Ann <a@x.example>\nSent：Monday\nTo：b@x.example\nSubject：Re: AE-1",
        "发件人： Ann <a@x.example>\n发送时间： 2026-12-07 10:00\n"
        "收件人： b@x.example\n主题： AE-1",
        "发件人：Ann <a@x.example>\n发送时间：2026-12-07 10:00\n收件人：b@x.example\n"
        "抄送：c@x.example\n主题：AE-1",
    ],
    ids=["english_spaced", "english_tight", "chinese_spaced", "chinese_tight_cc"],
)
def test_split_reply_cuts_full_width_colon_headers_mục_4_2(header: str) -> None:
    new, quoted = split_reply(f"Weight 652 lbs\n\n{header}\n\nold text")
    assert new.strip() == "Weight 652 lbs"
    assert quoted.startswith(header.splitlines()[0])
    assert "old text" in quoted


def test_split_reply_keeps_full_width_from_without_header_fields_mục_4_2() -> None:
    body = "From： the dock side we have 2 doors\nThanks"
    assert split_reply(body) == (body, "")


@pytest.mark.parametrize(
    "name",
    ["From", "Sent", "To", "Cc", "Subject", "发件人", "发送时间", "收件人", "抄送", "主题"],
)
def test_is_header_line_accepts_full_width_colon_mục_4_2(name: str) -> None:
    from falcon.agent.cleaning.email_cleaner import is_header_line

    assert is_header_line(f"{name}： value")
    assert is_header_line(f"> {name}：value")


@pytest.mark.parametrize(
    "line",
    ["Total weight： 652 lbs", "Please send it to the dock： door 2", "总重量：652 lbs"],
)
def test_is_header_line_rejects_other_full_width_colon_lines_mục_4_2(line: str) -> None:
    from falcon.agent.cleaning.email_cleaner import is_header_line

    assert not is_header_line(line)


# --- cleaning_spec.md mục 4.3: hai đoạn chân thư của Baylink ---


@pytest.mark.parametrize("colon", [" : ", ": ", "： ", " ： ", "："])
def test_strip_disclaimers_removes_warning_footer_mục_4_3(colon: str) -> None:
    body = (
        f"Pallet count is 3.\n\nWarning{colon}The information contained in this message is "
        "for the named recipient.\nSECOND-LINE of the same paragraph.\n\nCargo ships Friday."
    )
    result = strip_disclaimers(body)
    assert "information contained" not in result
    assert "SECOND-LINE" not in result
    assert "Pallet count is 3." in result
    assert "Cargo ships Friday." in result


def test_strip_disclaimers_removes_search_notes_footer_mục_4_3() -> None:
    body = (
        "Pallet count is 3.\n\n"
        "*** Notes: all air shipments will be subject to search and inspect. ***\n\n"
        "Cargo ships Friday."
    )
    result = strip_disclaimers(body)
    assert "search and inspect" not in result
    assert "Notes" not in result
    assert "Pallet count is 3." in result
    assert "Cargo ships Friday." in result


@pytest.mark.parametrize(
    "body",
    [
        "Warning : the forklift at door 2 is broken.",
        "Please read the warning : the information on the label is wrong.",
        "Notes: please call the driver before pickup.",
        "*** Notes: driver must bring a photo ID. ***",
        "My notes: all 3 pallets passed search and inspect.",
    ],
    ids=["warning_line", "warning_mid", "notes_line", "notes_stars", "notes_mid"],
)
def test_strip_disclaimers_keeps_other_warning_and_notes_mục_4_3(body: str) -> None:
    assert strip_disclaimers(body) == body


# --- cleaning_spec.md mục 4.3: mẫu hai vế chỉ khớp trong cùng một câu ---


@pytest.mark.parametrize("end", [".", "!", "?"])
@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("This email is to confirm pickup of the cargo", "Our rate stays confidential between us."),
        ("This e-mail covers the booking", "Please keep the price confidential."),
        ("Member of our team will meet the driver", "The dock network is down today."),
    ],
    ids=["email_confidential", "e_mail_confidential", "member_network"],
)
@pytest.mark.parametrize("separator", [" ", "\n"], ids=["one_line", "two_lines"])
def test_strip_disclaimers_keeps_parts_in_different_sentences_mục_4_3(
    first: str, second: str, end: str, separator: str
) -> None:
    body = f"{first}{end}{separator}{second}\nCargo ships Friday."
    assert strip_disclaimers(body) == body


@pytest.mark.parametrize(
    "body",
    [
        "This email is to confirm pickup of the cargo.\n"
        "Our rate stays confidential between us.\n"
        "Cargo ships Friday.",
        "Member of our team will meet the driver.\n"
        "The dock network is down today.\n"
        "Cargo ships Friday.",
    ],
    ids=["email_confidential", "member_network"],
)
def test_strip_disclaimers_keeps_three_line_email_mục_4_3(body: str) -> None:
    assert strip_disclaimers(body) == body


# Đoạn chèn giữa hai vế, dài hơn hẳn 120 ký tự và không có dấu kết câu.
LONG_GAP = "with the pallet count and dock door for the driver, " * 3


@pytest.mark.parametrize(
    "sentence",
    [
        f"This email is sent {LONG_GAP}and the rate is confidential.",
        f"Member of our team arrives {LONG_GAP}before the network check.",
    ],
    ids=["email_confidential", "member_network"],
)
def test_strip_disclaimers_keeps_parts_over_120_chars_apart_mục_4_3(sentence: str) -> None:
    body = f"{sentence}\nCargo ships Friday."
    assert strip_disclaimers(body) == body


@pytest.mark.parametrize(
    "notice",
    [
        "This e-mail and any attachments are confidential.",
        "This email, including every file sent with it, is intended only for the addressee "
        "and is confidential.",
        "This e-mail and any attachments\nare confidential.",
        "This email and the files sent with it are strictly\nconfidential and privileged.",
        "Member of Zeta Global Logistics Network",
        "Member of the Zeta Global Freight\nForwarders Network.",
    ],
    ids=[
        "email_one_line",
        "email_long_sentence",
        "email_wrapped",
        "email_wrapped_long",
        "member_one_line",
        "member_wrapped",
    ],
)
def test_strip_disclaimers_removes_single_sentence_notice_mục_4_3(notice: str) -> None:
    body = f"Pallet count is 3.\n\n{notice}\n\nCargo ships Friday."
    assert strip_disclaimers(body) == "Pallet count is 3.\n\n\nCargo ships Friday."


# --- cleaning_spec.md mục 4.3: câu mở đầu "This email ... intended only/solely for" ---


@pytest.mark.parametrize(
    "opening",
    [
        "This email is intended only for the named recipient.",
        "This e-mail is intended solely for the addressee.",
        "This email and any attachments are intended only for the named recipient.",
        "The contents of this e-mail and any attachments are intended solely for the addressee.",
        "NOTE: This email is intended only for the named recipient.",
        "NOTICE: This e-mail is intended solely for the addressee.",
        "Confidentiality: This email is intended only for the named recipient.",
        "This email and any files sent with it\nare intended solely for the addressee.",
        "The contents of this e-mail are intended\nonly for the named recipient.",
    ],
    ids=[
        "is_only",
        "is_solely",
        "are_only",
        "contents_solely",
        "note_prefix",
        "notice_prefix",
        "confidentiality_prefix",
        "wrapped_solely",
        "wrapped_only",
    ],
)
def test_strip_disclaimers_removes_intended_for_notice_mục_4_3(opening: str) -> None:
    body = (
        f"Pallet count is 3.\n\n{opening} If you received it in error, delete it.\n"
        "Any copying or forwarding is not permitted.\n"
        "It may contain confidential information. LAST-LINE of the same notice.\n\n"
        "Cargo ships Friday."
    )
    assert strip_disclaimers(body) == "Pallet count is 3.\n\n\nCargo ships Friday."


@pytest.mark.parametrize("end", [".", "!", "?"])
@pytest.mark.parametrize("qualifier", ["only", "solely"])
@pytest.mark.parametrize("separator", [" ", "\n"], ids=["one_line", "two_lines"])
def test_strip_disclaimers_keeps_intended_for_in_other_sentence_mục_4_3(
    end: str, qualifier: str, separator: str
) -> None:
    body = (
        f"This email has the dock schedule{end}{separator}"
        f"The gate pass is intended {qualifier} for the driver.\nCargo ships Friday."
    )
    assert strip_disclaimers(body) == body


def test_strip_disclaimers_keeps_intended_for_over_120_chars_apart_mục_4_3() -> None:
    body = (
        f"This email is sent {LONG_GAP}and the pass is intended only for him.\nCargo ships Friday."
    )
    assert strip_disclaimers(body) == body


# --- cleaning_spec.md mục 4.2: "On ... wrote:" bị ngắt thành nhiều dòng ---


@pytest.mark.parametrize(
    "opening",
    [
        "On Mon, Dec 7, 2026 at 3:00 PM,\nAnn Lee <ann@zeta.example>\nwrote:",
        "On Mon, Dec 7, 2026 at 3:00 PM,\nAnn Lee\n<ann@zeta.example> wrote:",
        "On Mon, Dec 7, 2026 at 3:00 PM,\n\nAnn Lee <ann@zeta.example>\nwrote:",
        "On Mon, Dec 7, 2026 at 3:00 PM,\nAnn Lee <ann@zeta.example>\n\nwrote:",
        "On Mon, Dec 7, 2026 at 3:00 PM,\n\n\nAnn Lee <ann@zeta.example>\n  \n\nwrote:",
        "On Mon, Dec 7, 2026 at 3:00 PM Ann Lee\n\n<ann@zeta.example> wrote:",
    ],
    ids=[
        "three_lines",
        "wrote_ends_second_line",
        "blank_after_date",
        "blank_before_wrote",
        "many_blank_lines",
        "two_parts_with_blank",
    ],
)
def test_split_reply_cuts_on_wrote_split_over_lines_mục_4_2(opening: str) -> None:
    new, quoted = split_reply(f"Weight 652 lbs\n\n{opening}\n\nold text")
    assert new.strip() == "Weight 652 lbs"
    assert quoted.startswith(opening.splitlines()[0])
    assert "old text" in quoted


@pytest.mark.parametrize("separator", ["\n", "\n\n"], ids=["no_blank", "blank_lines"])
def test_split_reply_keeps_wrote_on_third_non_blank_line_mục_4_2(separator: str) -> None:
    body = separator.join(
        [
            "On Dec 7 the cargo arrives.",
            "Please book the truck.",
            "Door 2 is open.",
            "Here is what the driver wrote:",
            "call me first",
        ]
    )
    assert split_reply(body) == (body, "")


@pytest.mark.parametrize(
    "body",
    [
        "On behalf of our team,\nAnn Lee\nwrote:\ncall me first",
        "On behalf of our team,\n\nwrote:\ncall me first",
        "On behalf of our team,\nplease see what the driver\n\nwrote:\ncall me first",
    ],
    ids=["second_line", "blank_then_wrote", "blank_second_line"],
)
def test_split_reply_keeps_split_wrote_when_on_line_has_no_digit_mục_4_2(body: str) -> None:
    assert split_reply(body) == (body, "")


def test_split_reply_digit_must_be_on_the_on_line_mục_4_2() -> None:
    body = "On behalf of our team,\n3 pallets are ready\nthe driver wrote:\ncall me first"
    assert split_reply(body) == (body, "")


def test_split_reply_cuts_on_line_without_digit_wrote_next_line_mục_4_2() -> None:
    new, quoted = split_reply(
        "Weight 652 lbs\n\nOn Monday Ann Lee\n<ann@zeta.example> wrote:\nold text"
    )
    assert new.strip() == "Weight 652 lbs"
    assert quoted.startswith("On Monday")


def test_split_reply_keeps_dated_on_line_without_wrote_mục_4_2() -> None:
    body = "On Dec 7 the cargo arrives.\n\nPlease book the truck.\n\nThanks"
    assert split_reply(body) == (body, "")

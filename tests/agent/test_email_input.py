"""Test `build_email_blocks` và `render_prompt` (`classification_spec_v3.md` mục 3, 8).

Giả định đường import: `falcon.agent.classification.email_input` chứa `EmailBlock`,
`build_email_blocks`, `render_prompt`.
"""

import pytest

from falcon.agent.classification.email_input import (
    EmailBlock,
    build_email_blocks,
    render_prompt,
)
from falcon.agent.cleaning.known_templates import PICKUP_REQUEST_MARKER
from falcon.agent.cleaning.signature_llm import pending_blocks
from falcon.backend.shipments.models import EmailView, SignatureFields

from .classification_v3_data import DIRECTORY, KEN, MARIA, OPS, STRANGER, at, mail


def _text(emails: list[EmailView], email_id: int) -> str:
    return build_email_blocks(emails, DIRECTORY)[email_id].text


def test_block_numbering_and_keys_mục_3_1() -> None:
    """Mục 3.1: n theo thời gian gửi (1-based), khóa theo email_id."""
    emails = [mail(30, sent_at=at(3)), mail(10, sent_at=at(1)), mail(20, sent_at=at(2))]
    blocks = build_email_blocks(emails, DIRECTORY)
    assert set(blocks) == {10, 20, 30}
    assert [(blocks[i].n, blocks[i].email_id) for i in (10, 20, 30)] == [(1, 10), (2, 20), (3, 30)]
    assert 'n="2"' in blocks[20].text


def test_block_has_headers_with_cc_mục_3_1() -> None:
    """Mục 3.1: có From/To/Cc/Subject; Cc có mặt."""
    email = mail(1, to=[MARIA], cc=[KEN], subject="Re: AE-100 (SHIPPER) hello")
    text = _text([email], 1)
    for prefix in ("From:", "To:", "Cc:", "Subject:", "Body:"):
        assert prefix in text
    assert "Re: AE-100 (SHIPPER) hello" in text
    assert KEN in text.split("Cc:")[1].split("Subject:")[0]


def test_block_display_names_and_groups_mục_3_1() -> None:
    """Mục 3.1: tên hiển thị trong header và [nhóm] tra bảng; Baylink [internal]; lạ [unknown]."""
    email = mail(
        1,
        from_name="Olive Ops",
        to=[MARIA, STRANGER],
        to_names=["Maria Lopez", "Pat Stranger"],
        cc=[KEN],
        cc_names=["Ken Agent"],
    )
    text = _text([email], 1)
    lines = {line.split(":", 1)[0]: line for line in text.splitlines() if ":" in line}
    assert f"Olive Ops <{OPS}> [internal]" in lines["From"]
    assert f"Maria Lopez <{MARIA}> [shipper]" in lines["To"]
    assert f"Pat Stranger <{STRANGER}> [unknown]" in lines["To"]
    assert f"Ken Agent <{KEN}> [agency]" in lines["Cc"]


def test_block_keeps_long_recipient_list_mục_3_1() -> None:
    """Mục 3.1: danh sách To dài giữ đủ."""
    many = [f"user{i}@shipper.example" for i in range(25)]
    text = _text([mail(1, to=many)], 1)
    assert all(addr in text for addr in many)


def test_block_attachments_skip_images_mục_3_1() -> None:
    """Mục 3.1: Attachments liệt kê tên file không phải ảnh."""
    email = mail(1, attachments=["SED-SLI.pdf"])
    assert "Attachments:" in _text([email], 1)
    assert "SED-SLI.pdf" in _text([email], 1)


def test_block_has_no_whole_email_group_label_mục_2() -> None:
    """Mục 2/3.1: không đưa nhãn nhóm do code tính cho cả email (channel)."""
    text = _text([mail(1, to=[MARIA])], 1)
    assert "channel" not in text.lower()
    assert "group:" not in text.lower()


def test_block_drops_quoted_text_mục_3_2() -> None:
    """Mục 3.2: phần thư trích dẫn bị bỏ, phần mới được giữ."""
    body = (
        "Fresh reply sentence.\n\n"
        "On Mon, Nov 2, 2026 at 9:00 AM Maria <maria@shipper.example> wrote:\n"
        "> OLD-QUOTED-SECRET line\n"
    )
    text = _text([mail(1, body=body)], 1)
    assert "Fresh reply sentence." in text
    assert "OLD-QUOTED-SECRET" not in text


def test_block_empty_new_body_mục_3_2() -> None:
    """Mục 3.2: phần mới rỗng thì Body ghi `(không có nội dung mới)`, vẫn có header và subject."""
    body = "On Mon, Nov 2, 2026 at 9:00 AM Maria <maria@shipper.example> wrote:\n> only quoted\n"
    text = _text([mail(1, body=body, subject="Re: AE-100 ping")], 1)
    assert "(không có nội dung mới)" in text
    assert "Re: AE-100 ping" in text
    assert "only quoted" not in text


def test_block_keeps_please_advise_list_mục_3_2() -> None:
    """Mục 3.2: danh sách "Please advise: A) ..." của Baylink được giữ nguyên."""
    body = "Hi Maria,\nPlease advise:\nA) Total pieces\nB) Weight of each piece\nThanks"
    text = _text([mail(1, body=body)], 1)
    for fragment in ("Please advise:", "A) Total pieces", "B) Weight of each piece"):
        assert fragment in text
    assert PICKUP_REQUEST_MARKER not in text


def test_block_repeated_tail_of_external_kept_without_fields() -> None:
    """`cleaning_spec.md` mục 4.4, 9: khối tìm bằng dòng lặp, chưa rút trường thì giữ nguyên."""
    boiler = "Holiday notice: our office closes on the 25th for the festival."
    emails = [
        mail(i, sender=MARIA, to=[OPS], body=f"Real content number {i}.\n{boiler}")
        for i in (1, 2, 3)
    ]
    blocks = build_email_blocks(emails, DIRECTORY)
    for email_id in (1, 2, 3):
        text = blocks[email_id].text
        assert f"Real content number {email_id}." in text
        assert text.index("Real content") < text.index("Holiday notice")
        assert not _signature_lines(text)


def test_block_repeated_tail_of_internal_replaced_by_compact_signature() -> None:
    """`cleaning_spec.md` mục 4.4, 9: không có câu chào kết thì dùng dòng lặp."""
    tail = "Ni Operator\nBaylink Shipping Inc.\nTel: 555-010-4455\nBOILER-NOTE"
    emails = [
        mail(i, sender=OPS, from_name="Ni Operator", body=f"Content {i}.\n{tail}")
        for i in (1, 2, 3)
    ]
    ((key, _),) = pending_blocks(emails, set())
    text = build_email_blocks(emails, DIRECTORY, signatures={key: BAYLINK})[2].text
    _assert_compact(text, BAYLINK_LINES)
    assert "Content 2." in text
    assert "BOILER-NOTE" not in text


SIGNATURE = (
    "Regards,\nMaria Lopez\nZeta Freight LLC\n12 Sample Road, Springfield, IL 60000\n"
    "Tel: 555-010-2233\nFax: 555-010-9999\nwww.zeta.example"
)
FIELDS = SignatureFields(
    company="Zeta Freight LLC",
    address="12 Sample Road, Springfield, IL 60000",
    phone="555-010-2233",
)


BAYLINK = SignatureFields(company="Baylink Shipping Inc.", phone="555-010-4455")
BAYLINK_LINES = [
    "Ni Operator",
    f"Email: {OPS}",
    "Baylink Shipping Inc.",
    "Tel: 555-010-4455",
]
MARIA_LINES = [
    "Maria Lopez",
    f"Email: {MARIA}",
    "Zeta Freight LLC",
    "12 Sample Road, Springfield, IL 60000",
    "Tel: 555-010-2233",
]


def _signature_lines(text: str) -> list[str]:
    """Các dòng `--` mở đầu chữ ký rút gọn."""
    return [line for line in text.splitlines() if line == "--" or line.startswith("-- ")]


def _assert_compact(text: str, lines: list[str]) -> None:
    """Mục 9: đúng một dòng `--`, ngay sau là các dòng chữ ký."""
    assert _signature_lines(text) == ["--"]
    printed = text.splitlines()
    start = printed.index("--") + 1
    assert printed[start : start + len(lines)] == lines


def _maria(body: str) -> EmailView:
    return mail(1, sender=MARIA, from_name="Maria Lopez", to=[OPS], body=body)


def _known(email: EmailView, fields: SignatureFields) -> dict[str, SignatureFields]:
    """Khóa theo `block_key` của khối mà `pending_blocks` lấy ra (mục 9)."""
    ((key, _),) = pending_blocks([email], set())
    return {key: fields}


def test_block_compact_signature_from_fields() -> None:
    """`cleaning_spec.md` mục 1, 9: `--` rồi tên, email, công ty, địa chỉ, điện thoại."""
    email = _maria(f"Cargo is ready.\n\n{SIGNATURE}")
    blocks = build_email_blocks([email], DIRECTORY, signatures=_known(email, FIELDS))
    text = blocks[1].text
    _assert_compact(text, MARIA_LINES)
    assert text.index("Cargo is ready.") < text.index("\n--\n")
    for gone in ("Regards,", "Fax", "555-010-9999", "www.zeta.example"):
        assert gone not in text
    assert text.count("Tel:") == 1


@pytest.mark.parametrize("fields", [None, SignatureFields()], ids=["unknown", "empty"])
def test_block_keeps_signature_block_without_fields(fields: SignatureFields | None) -> None:
    """`cleaning_spec.md` mục 5, 9: chưa gọi hoặc không rút được thì giữ nguyên khối."""
    email = _maria(f"Cargo is ready.\n\n{SIGNATURE}")
    known = None if fields is None else _known(email, fields)
    text = build_email_blocks([email], DIRECTORY, signatures=known)[1].text
    assert not _signature_lines(text)
    for line in SIGNATURE.splitlines():
        assert line in text
    assert text.index("Cargo is ready.") < text.index("Zeta Freight LLC")


BAYLINK_BLOCK = "Best,\nNi Operator\nBaylink Shipping Inc.\nTel: 555-010-4455"


def test_block_internal_signature_same_format_as_external() -> None:
    """`cleaning_spec.md` mục 1, 5: nhân viên Baylink cùng định dạng."""
    email = mail(1, sender=OPS, from_name="Ni Operator", body=f"Booked.\n\n{BAYLINK_BLOCK}")
    text = build_email_blocks([email], DIRECTORY, signatures=_known(email, BAYLINK))[1].text
    _assert_compact(text, BAYLINK_LINES)
    assert "Booked." in text
    assert "Best," not in text


def test_block_internal_keeps_signature_block_without_fields() -> None:
    """`cleaning_spec.md` mục 5: chưa rút thì giữ nguyên khối, kể cả người Baylink."""
    email = mail(1, sender=OPS, from_name="Ni Operator", body=f"Booked.\n\n{BAYLINK_BLOCK}")
    text = _text([email], 1)
    assert not _signature_lines(text)
    for line in BAYLINK_BLOCK.splitlines():
        assert line in text


def test_block_keeps_cargo_line_below_signature() -> None:
    """`cleaning_spec.md` mục 4.4."""
    email = _maria(f"Cargo is ready.\n\n{SIGNATURE}\nP.S. 2 pallets, 1200 lbs")
    text = build_email_blocks([email], DIRECTORY, signatures=_known(email, FIELDS))[1].text
    assert "P.S. 2 pallets, 1200 lbs" in text
    _assert_compact(text, MARIA_LINES)


def test_block_thanks_in_the_middle_keeps_following_content() -> None:
    """`cleaning_spec.md` mục 4.4, 7: thay khối bằng chữ ký rút gọn không làm mất nội dung thư."""
    email = _maria(
        f"Booking is confirmed.\nThanks.\nThe driver will call the warehouse.\n\n{SIGNATURE}"
    )
    text = build_email_blocks([email], DIRECTORY, signatures=_known(email, FIELDS))[1].text
    for kept in ("Booking is confirmed.", "Thanks.", "The driver will call the warehouse."):
        assert kept in text
    _assert_compact(text, MARIA_LINES)
    assert text.count("Tel:") == 1


def test_block_strips_media_disclaimers_and_webmail_quote() -> None:
    """`cleaning_spec.md` mục 4.1-4.3, 6."""
    body = (
        "Cargo is ready. [cid:image001.png@01DB] [image: logo]\n\n"
        "CONFIDENTIALITY NOTICE: SECRET-NOTICE.\n\n"
        "Sender: Ann\nSend Time: Monday\nReceiver: ops\nSubject: AE-100\n\nOLD-QUOTED line"
    )
    text = _text([_maria(body)], 1)
    assert "Cargo is ready." in text
    for gone in ("[cid:", "[image:", "SECRET-NOTICE", "Send Time:", "OLD-QUOTED"):
        assert gone not in text


def test_internal_addresses_param_mục_3_3() -> None:
    """Mục 3.3: địa chỉ trong internal_addresses ghi [internal]."""
    gmail = "staff@gmail.example"
    email = mail(1, sender=gmail, to=[MARIA])
    blocks = build_email_blocks([email], DIRECTORY, internal_addresses=frozenset({gmail}))
    from_line = next(line for line in blocks[1].text.splitlines() if line.startswith("From:"))
    assert "[internal]" in from_line


def _three() -> dict[int, EmailBlock]:
    emails = [mail(i, sent_at=at(i)) for i in (1, 2, 3, 4, 5)]
    return build_email_blocks(emails, DIRECTORY)


def test_render_prompt_roles_mục_3_1() -> None:
    """Mục 3.1/8: role đúng cho current và previous-1..3."""
    blocks = _three()
    prompt = render_prompt(blocks[5], [blocks[4], blocks[3], blocks[2]])
    assert prompt.count('role="current"') == 1
    for k in (1, 2, 3):
        assert prompt.count(f'role="previous-{k}"') == 1
    current_line = next(line for line in prompt.splitlines() if 'role="current"' in line)
    assert 'n="5"' in current_line
    prev1 = next(line for line in prompt.splitlines() if 'role="previous-1"' in line)
    assert 'n="4"' in prev1


def test_render_prompt_no_previous_mục_3_3() -> None:
    """Mục 3.3: không có previous thì chỉ có khối current."""
    blocks = _three()
    prompt = render_prompt(blocks[1], [])
    assert prompt.count("<email ") == 1
    assert 'role="current"' in prompt
    assert "previous" not in prompt.replace("Unique body", "")


def test_render_prompt_previous_order_nearest_first_mục_3_3() -> None:
    """Mục 3.3/8: thứ tự previous giữ nguyên, gần nhất trước."""
    blocks = _three()
    prompt = render_prompt(blocks[5], [blocks[4], blocks[3]])
    assert prompt.index('role="previous-1"') < prompt.index('role="previous-2"')
    assert prompt.index("Unique body line 4") < prompt.index("Unique body line 3")


def test_render_prompt_four_previous_raises_mục_3_3() -> None:
    """Mục 3.3/8: quá 3 previous thì ValueError."""
    blocks = _three()
    with pytest.raises(ValueError):  # noqa: PT011
        render_prompt(blocks[5], [blocks[4], blocks[3], blocks[2], blocks[1]])


# --- thư gần giống nhau, không có câu chào (cleaning_spec.md mục 4.4) ---


def _series(*lines: str, unique: bool = True) -> list[EmailView]:
    """Ba thư cùng một người gửi nội bộ; `unique` thêm một dòng riêng ở đầu mỗi thư."""
    return [
        mail(
            i,
            sender=OPS,
            from_name="Ni Operator",
            body="\n".join([f"Shipment note {i}."] * unique + list(lines)),
        )
        for i in (1, 2, 3)
    ]


SIGN_LINES = ("Ni Operator", "Baylink Shipping Inc.", "Tel: 555-010-4455")


@pytest.mark.parametrize(
    "lines",
    [
        ("Cargo arrived at the warehouse.", "We will update you."),
        ("Cargo arrived at the warehouse.", *SIGN_LINES),
    ],
    ids=["no_sign", "with_sign"],
)
def test_block_never_cuts_whole_repeated_email(lines: tuple[str, ...]) -> None:
    """Không bao giờ cắt hết nội dung khi cả thư lặp lại."""
    emails = _series(*lines, unique=False)
    for email in emails:
        text = _text(emails, email.id)
        for line in lines:
            assert line in text
        assert "(không có nội dung mới)" not in text


def test_block_repeated_tail_without_sign_is_not_cut() -> None:
    """Khối do dòng lặp phải có dấu hiệu chữ ký."""
    emails = _series("Cargo arrived at the warehouse.", "We will update you.")
    text = _text(emails, 2)
    assert "Cargo arrived at the warehouse." in text
    assert "We will update you." in text
    assert not _signature_lines(text)


def test_block_repeated_content_lines_stay_in_body() -> None:
    """Dòng nội dung trong đuôi lặp ở lại thân, chữ ký vẫn được thay."""
    content = (
        "Total weight: 1200 lbs",
        "Rate: $450.00",
        "Pickup appointment at 2:00 PM",
        "Can the driver come early?",
        "Please confirm receipt.",
    )
    emails = _series(*content, *SIGN_LINES)
    ((key, _),) = pending_blocks(emails, set())
    text = build_email_blocks(emails, DIRECTORY, signatures={key: BAYLINK})[2].text
    for line in content:
        assert line in text
    _assert_compact(text, BAYLINK_LINES)
    assert text.count("555-010-4455") == 1


def test_block_long_repeated_tail_is_not_cut() -> None:
    """Khối dài hơn 40 dòng không trống là nội dung."""
    letters = "abcdefghijklmnopqrstuvwxyz"
    notes = [f"Handling note {letters[i // 26]}{letters[i % 26]}" for i in range(45)]
    text = _text(_series(*notes, *SIGN_LINES), 2)
    for line in (*notes, "Tel: 555-010-4455"):
        assert line in text
    assert not _signature_lines(text)

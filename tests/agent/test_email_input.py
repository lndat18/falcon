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
from falcon.agent.extraction.known_templates import PICKUP_REQUEST_MARKER
from falcon.backend.shipments.models import EmailView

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


def test_block_drops_trailing_repeats_boilerplate_mục_3_2() -> None:
    """Mục 3.2: boilerplate và chữ ký lặp ở đuôi (theo người gửi, cả shipment) bị bỏ."""
    boiler = "Holiday notice: our office closes on the 25th for the festival."
    emails = [
        mail(i, sender=MARIA, to=[OPS], body=f"Real content number {i}.\n{boiler}")
        for i in (1, 2, 3)
    ]
    blocks = build_email_blocks(emails, DIRECTORY)
    for email_id in (1, 2, 3):
        assert f"Real content number {email_id}." in blocks[email_id].text
        assert "Holiday notice" not in blocks[email_id].text


def test_block_one_line_signature_mục_3_2() -> None:
    """Mục 3.2: chữ ký rút một dòng `-- tên | công ty | email` (email cho người ngoài)."""
    sig = "Regards,\nMaria Lopez\nZeta Freight LLC\nTel: 555-010-2233"
    emails = [
        mail(i, sender=MARIA, from_name="Maria Lopez", to=[OPS], body=f"Content {i}.\n{sig}")
        for i in (1, 2, 3)
    ]
    text = build_email_blocks(emails, DIRECTORY)[2].text
    sig_lines = [line for line in text.splitlines() if line.startswith("-- ")]
    assert len(sig_lines) == 1
    assert "Maria Lopez" in sig_lines[0]
    assert "Zeta Freight LLC" in sig_lines[0]
    assert MARIA in sig_lines[0]
    assert "Tel: 555-010-2233" not in text
    assert "Regards," not in text


def test_block_internal_signature_has_no_address_mục_3_2() -> None:
    """Mục 3.2: chữ ký nhân viên Baylink không kèm địa chỉ email."""
    sig = "Best,\nNi Operator\nBaylink Shipping Inc."
    emails = [
        mail(i, sender=OPS, from_name="Ni Operator", body=f"Content {i}.\n{sig}") for i in (1, 2, 3)
    ]
    text = build_email_blocks(emails, DIRECTORY)[3].text
    sig_lines = [line for line in text.splitlines() if line.startswith("-- ")]
    assert len(sig_lines) == 1
    assert OPS not in sig_lines[0]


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

"""Test tách khối chữ ký, khóa khối, kiểm tra trường và chữ ký rút gọn (`cleaning_spec.md`).

Dữ liệu bịa hoàn toàn.
"""

import pytest

from falcon.agent.cleaning.signature import (
    block_key,
    check_repeated_block,
    is_internal,
    signature_text,
    split_signature,
    verify_fields,
)
from falcon.backend.shipments.models import SignatureFields

SIGNATURE = "Maria Lopez\nZeta Freight LLC\nTel: 555-010-2233"
MARIA = "maria@zeta.example"


def test_is_internal() -> None:
    assert is_internal("Ab01@BaylinkUSA.com")
    assert not is_internal("laura@acmegroup.com")
    assert not is_internal("alexkimae@gmail.com")
    assert is_internal("alexkimae@gmail.com", frozenset({"alexkimae@gmail.com"}))


def test_signature_fields_default_to_none_mục_9() -> None:
    fields = SignatureFields()
    assert (fields.name, fields.company, fields.address, fields.phone) == (None, None, None, None)


# --- split_signature (mục 4.4) ---


@pytest.mark.parametrize(
    "closer",
    [
        "Regards",
        "Best Regards",
        "Kind Regards,",
        "Warm Regards",
        "Thanks",
        "Thanks.",
        "Thanks & Regards,",
        "Thank you!",
        "Sincerely,",
        "Cheers",
        "Best,",
        "Rgds",
        "B.Rgds",
    ],
)
def test_split_signature_cuts_at_each_closer_mục_4_4(closer: str) -> None:
    body, block = split_signature(f"Cargo is ready.\n\n{closer}\n{SIGNATURE}")
    assert body.strip() == "Cargo is ready."
    assert block.splitlines()[0].strip() == closer
    assert "Zeta Freight LLC" in block
    assert "555-010-2233" in block


@pytest.mark.parametrize(
    "sign",
    ["Tel: 555-010-2233", "Zeta Freight LLC", "maria@zeta.example", "www.zeta.example"],
    ids=["phone", "company", "email", "website"],
)
def test_split_signature_each_kind_of_sign_is_enough_mục_4_4(sign: str) -> None:
    body, block = split_signature(f"Cargo is ready.\n\nRegards,\nMaria\n{sign}")
    assert body.strip() == "Cargo is ready."
    assert sign in block


@pytest.mark.parametrize(
    "text",
    [
        "Booking is confirmed.\nThanks.\nPlease send the packing list when you can.",
        "Cargo is ready.\n\nRegards,\nMaria",
    ],
)
def test_split_signature_without_sign_keeps_body_mục_4_4(text: str) -> None:
    body, block = split_signature(text)
    assert block == ""
    assert body.strip() == text


def test_split_signature_closer_must_be_whole_line_mục_4_4() -> None:
    text = f"Thanks for the update, cargo is ready.\n{SIGNATURE}"
    body, block = split_signature(text)
    assert block == ""
    assert body.strip() == text


@pytest.mark.parametrize(
    "kept",
    [
        "Dims: 48x40x60 in",
        "Total weight: 1200 lbs",
        "Rate: $450.00",
        "Pickup appointment at 2:00 PM",
        "P.S. Use the back gate.",
        "Can the driver come on Friday?",
        "Please use the back gate.",
        "Kindly confirm the booking.",
        "Pls send the packing list.",
    ],
    ids=["measure", "weight", "money", "time", "ps", "question", "please", "kindly", "pls"],
)
def test_split_signature_keeps_cargo_lines_in_body_mục_4_4(kept: str) -> None:
    body, block = split_signature(f"Cargo is ready.\n\nRegards,\n{SIGNATURE}\n\n{kept}")
    assert "Cargo is ready." in body
    assert kept in body
    assert kept not in block
    assert "Zeta Freight LLC" in block
    assert "Zeta Freight LLC" not in body


def test_split_signature_thanks_in_the_middle_keeps_content_mục_4_4() -> None:
    """Câu chào CUỐI có dấu hiệu chữ ký mới là điểm cắt."""
    middle = "Booking is confirmed.\nThanks.\nThe driver will call the warehouse."
    body, block = split_signature(f"{middle}\n\nRegards,\n{SIGNATURE}")
    assert body.strip() == middle
    assert block.splitlines()[0].strip() == "Regards,"
    assert "Zeta Freight LLC" in block


def test_split_signature_last_closer_without_sign_is_ignored_mục_4_4() -> None:
    body, block = split_signature(f"Cargo is ready.\n\nRegards,\n{SIGNATURE}\nThanks")
    assert body.strip() == "Cargo is ready."
    assert block.splitlines()[0].strip() == "Regards,"


# --- block_key (mục 9) ---


def test_block_key_ignores_address_case_spaces_and_blank_lines_mục_9() -> None:
    block = f"Regards,\n{SIGNATURE}"
    noisy = "Regards,\n\nMaria   Lopez  \nZeta Freight  LLC\n\n\nTel:  555-010-2233\n"
    assert block_key(MARIA, block) == block_key("Maria@Zeta.EXAMPLE", noisy)


def test_block_key_differs_by_sender_and_content_mục_9() -> None:
    block = f"Regards,\n{SIGNATURE}"
    key = block_key(MARIA, block)
    assert key != block_key("ken@zeta.example", block)
    assert key != block_key(MARIA, block.replace("2233", "4455"))


def test_block_key_is_a_hash_mục_5() -> None:
    key = block_key(MARIA, f"Regards,\n{SIGNATURE}")
    assert key
    assert MARIA not in key
    assert "Zeta" not in key


# --- verify_fields (mục 5) ---

BLOCK = """Regards,
Maria Lopez
Zeta Freight LLC
12 Sample Road,
Springfield,   IL 60000
Tel: 555-010-2233
Fax: 555-010-9999
"""


def test_verify_fields_keeps_values_found_in_block_mục_5() -> None:
    fields = SignatureFields(
        name="MARIA LOPEZ",
        company="zeta freight llc",
        address="12 Sample Road, Springfield, IL 60000",
        phone="555-010-2233",
    )
    result = verify_fields(fields, BLOCK)
    assert result.name is not None
    assert result.company is not None
    assert result.address is not None
    assert result.name.casefold() == "maria lopez"
    assert result.company.casefold() == "zeta freight llc"
    assert result.address.split() == "12 Sample Road, Springfield, IL 60000".split()
    assert result.phone == "555-010-2233"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("name", "John Carter"),
        ("company", "Omega Cargo Inc"),
        ("address", "99 Invented Ave, Springfield, IL 60000"),
        ("phone", "555-010-7777"),
    ],
)
def test_verify_fields_drops_invented_value_only_mục_5(field: str, value: str) -> None:
    data = {"company": "Zeta Freight LLC", "phone": "555-010-2233", field: value}
    result = verify_fields(SignatureFields.model_validate(data), BLOCK)
    assert getattr(result, field) is None
    other = "company" if field != "company" else "phone"
    assert getattr(result, other) == data[other]


def test_verify_fields_drops_fax_number_mục_5() -> None:
    assert verify_fields(SignatureFields(phone="555-010-9999"), BLOCK).phone is None


def test_verify_fields_keeps_nulls_mục_5() -> None:
    assert verify_fields(SignatureFields(), BLOCK) == SignatureFields()


def test_verify_fields_keeps_notes_in_parentheses_mục_5() -> None:
    block = "Regards,\nSam Rivers (Mr)\nTel: 1-212-555-0100 (Office direct phone)"
    fields = SignatureFields(name="Sam Rivers (Mr)", phone="1-212-555-0100 (Office direct phone)")
    assert verify_fields(fields, block) == fields


# --- signature_text (mục 1, 9) ---

FULL = SignatureFields(
    name="M. Lopez",
    company="Zeta Freight LLC",
    address="12 Sample Road, Springfield, IL 60000",
    phone="555-010-2233",
)


def test_signature_text_one_field_per_line_in_order_mục_1() -> None:
    assert signature_text("Maria Lopez", MARIA, FULL) == (
        "M. Lopez\n"
        f"Email: {MARIA}\n"
        "Zeta Freight LLC\n"
        "12 Sample Road, Springfield, IL 60000\n"
        "Tel: 555-010-2233"
    )


def test_signature_text_baylink_staff_same_format_mục_1() -> None:
    """Không còn tham số `internal`: nhân viên Baylink cùng định dạng, giữ ghi chú trong ngoặc."""
    fields = SignatureFields(
        name="Sam Rivers (Mr)",
        company="BAYLINK SHIPPING INC.",
        address="SPRINGFIELD, NY 10000 USA",
        phone="1-212-555-0100 (Office direct phone)",
    )
    assert signature_text("Sam", "sr01@baylinkusa.com", fields) == (
        "Sam Rivers (Mr)\n"
        "Email: sr01@baylinkusa.com\n"
        "BAYLINK SHIPPING INC.\n"
        "SPRINGFIELD, NY 10000 USA\n"
        "Tel: 1-212-555-0100 (Office direct phone)"
    )


@pytest.mark.parametrize(
    ("field", "value", "line"),
    [
        ("company", "Zeta Freight LLC", "Zeta Freight LLC"),
        ("address", "12 Sample Road", "12 Sample Road"),
        ("phone", "555-010-2233", "Tel: 555-010-2233"),
    ],
)
def test_signature_text_skips_empty_lines_mục_9(field: str, value: str, line: str) -> None:
    fields = SignatureFields.model_validate({field: value})
    assert signature_text("Maria Lopez", MARIA, fields) == f"Maria Lopez\nEmail: {MARIA}\n{line}"


def test_signature_text_collapses_whitespace_inside_a_field_mục_9() -> None:
    fields = SignatureFields(
        name="Maria   Lopez",
        company="Zeta  Freight\nLLC",
        address="12 Sample Road,\n  Springfield,\tIL 60000",
        phone="555-010-2233\n(Direct)",
    )
    assert signature_text("", MARIA, fields).split("\n") == [
        "Maria Lopez",
        f"Email: {MARIA}",
        "Zeta Freight LLC",
        "12 Sample Road, Springfield, IL 60000",
        "Tel: 555-010-2233 (Direct)",
    ]


@pytest.mark.parametrize("header", ["", MARIA, "Maria Lopez"])
def test_signature_text_name_from_fields_first_mục_9(header: str) -> None:
    assert signature_text(header, MARIA, FULL).split("\n")[0] == "M. Lopez"


def test_signature_text_name_from_header_when_fields_have_none_mục_9() -> None:
    fields = SignatureFields(company="Zeta Freight LLC")
    assert signature_text("Maria Lopez", MARIA, fields).split("\n")[0] == "Maria Lopez"


@pytest.mark.parametrize("header", ["", "maria.lopez@zeta.example"])
def test_signature_text_name_built_from_address_mục_9(header: str) -> None:
    fields = SignatureFields(company="Zeta Freight LLC")
    name, email, company = signature_text(header, "maria.lopez@zeta.example", fields).split("\n")
    assert name.casefold() == "maria lopez"
    assert email == "Email: maria.lopez@zeta.example"
    assert company == "Zeta Freight LLC"


@pytest.mark.parametrize("sender", [MARIA, "ann@baylinkusa.com"])
@pytest.mark.parametrize(
    "fields",
    [None, SignatureFields(), SignatureFields(name="", company="", address="", phone="")],
    ids=["none", "all_none", "all_blank"],
)
def test_signature_text_without_fields_is_empty_mục_9(
    sender: str, fields: SignatureFields | None
) -> None:
    assert signature_text("Maria Lopez", sender, fields) == ""


@pytest.mark.parametrize("sender", [MARIA, "ann@baylinkusa.com"])
def test_signature_text_name_only_is_name_and_email_mục_9(sender: str) -> None:
    fields = SignatureFields(name="M. Lopez")
    assert signature_text("Maria Lopez", sender, fields) == f"M. Lopez\nEmail: {sender}"


# --- khối quá dài (mục 4.4) ---


def _notes(count: int) -> str:
    letters = "abcdefghijklmnopqrstuvwxyz"
    return "\n".join(f"Handling note {letters[i // 26]}{letters[i % 26]}" for i in range(count))


def test_split_signature_long_block_is_content_mục_4_4() -> None:
    text = f"Cargo is ready.\n\nRegards,\n{SIGNATURE}\n{_notes(60)}"
    body, block = split_signature(text)
    assert block == ""
    assert body.strip() == text


def test_split_signature_block_under_limit_is_cut_mục_4_4() -> None:
    body, block = split_signature(f"Cargo is ready.\n\nRegards,\n{SIGNATURE}\n{_notes(20)}")
    assert body.strip() == "Cargo is ready."
    assert "Zeta Freight LLC" in block


# --- dòng tài xế và số tham chiếu sau câu chào (mục 4.4) ---

DRIVER_PHONE = "555-010-7788"

REFERENCES = [
    "AWB 999-12345675",
    "MAWB# 999-12345675",
    "HAWB no. ZF12345",
    "BOL number 778812",
    "PRO: 45678901",
    "PO 4471",
    "PO #4471",
    "PO no.: 4471",
    "Tracking number: ZZ99900011",
    "tracking # 5550001234",
]

NOT_REFERENCES = [
    "PO Box 1234",
    "PO Box 1234, Springfield, IL 60000",
    "PRO 123",
    "AWB to follow, Suite 4471",
    "Expo 2026 exhibitor",
]


def _after_signature(*lines: str) -> str:
    return "\n".join(["Cargo is ready.", "", "Regards,", SIGNATURE, "", *lines])


def _assert_kept(body: str, block: str, *kept: str) -> None:
    body_lines = [line.strip() for line in body.splitlines()]
    block_lines = [line.strip() for line in block.splitlines()]
    for line in kept:
        assert line in body_lines
        assert line not in block_lines
    assert "Cargo is ready." in body_lines
    assert "Zeta Freight LLC" in block_lines
    assert "Tel: 555-010-2233" in block_lines
    assert "Zeta Freight LLC" not in body_lines


def _assert_cut(body: str, block: str, *cut: str) -> None:
    block_lines = [line.strip() for line in block.splitlines()]
    for line in cut:
        assert line in block_lines
        assert line not in body
    assert body.strip() == "Cargo is ready."


@pytest.mark.parametrize(
    "driver",
    ["Driver: John Doe", "Our driver is John Doe", f"DRIVER John Doe {DRIVER_PHONE}"],
)
def test_split_signature_keeps_driver_line_mục_4_4(driver: str) -> None:
    body, block = split_signature(_after_signature(driver))
    _assert_kept(body, block, driver)


@pytest.mark.parametrize("phone", [DRIVER_PHONE, "(555) 010-7788", "+1 555 010 7788"])
def test_split_signature_keeps_phone_only_line_after_driver_mục_4_4(phone: str) -> None:
    body, block = split_signature(_after_signature("Driver: John Doe", phone))
    _assert_kept(body, block, "Driver: John Doe", phone)


def test_split_signature_keeps_driver_lines_right_after_closer_mục_4_4() -> None:
    text = f"Cargo is ready.\n\nThanks,\nDriver: John Doe\n{DRIVER_PHONE}\n{SIGNATURE}"
    body, block = split_signature(text)
    _assert_kept(body, block, "Driver: John Doe", DRIVER_PHONE)


def test_split_signature_cuts_phone_line_without_driver_mục_4_4() -> None:
    body, block = split_signature(_after_signature(DRIVER_PHONE))
    _assert_cut(body, block, DRIVER_PHONE)


def test_split_signature_keeps_only_the_immediately_following_phone_mục_4_4() -> None:
    body, block = split_signature(_after_signature("Driver: John Doe", "Dock B", DRIVER_PHONE))
    _assert_kept(body, block, "Driver: John Doe")
    assert DRIVER_PHONE in block
    assert DRIVER_PHONE not in body


def test_split_signature_keeps_only_one_phone_line_after_driver_mục_4_4() -> None:
    second = "555-010-8899"
    body, block = split_signature(_after_signature("Driver: John Doe", DRIVER_PHONE, second))
    _assert_kept(body, block, "Driver: John Doe", DRIVER_PHONE)
    assert second in block
    assert second not in body


def test_split_signature_cuts_non_phone_line_after_driver_mục_4_4() -> None:
    body, block = split_signature(_after_signature("Driver: John Doe", "Omega Cargo Inc"))
    _assert_kept(body, block, "Driver: John Doe")
    assert "Omega Cargo Inc" in block
    assert "Omega Cargo Inc" not in body


def test_split_signature_driver_must_be_a_word_mục_4_4() -> None:
    body, block = split_signature(_after_signature("Screwdriver Supply"))
    _assert_cut(body, block, "Screwdriver Supply")


@pytest.mark.parametrize("reference", REFERENCES)
def test_split_signature_keeps_shipment_reference_mục_4_4(reference: str) -> None:
    body, block = split_signature(_after_signature(reference))
    _assert_kept(body, block, reference)


@pytest.mark.parametrize("line", NOT_REFERENCES)
def test_split_signature_cuts_non_reference_line_mục_4_4(line: str) -> None:
    body, block = split_signature(_after_signature(line))
    _assert_cut(body, block, line)


@pytest.mark.parametrize(
    "kept",
    [
        ["Driver: John Doe"],
        ["Driver: John Doe", DRIVER_PHONE],
        ["AWB 999-12345675"],
        ["PO #4471"],
        ["Tracking number: ZZ99900011"],
    ],
    ids=["driver", "driver_phone", "awb", "po", "tracking"],
)
def test_check_repeated_block_keeps_driver_and_reference_lines_mục_4_4(kept: list[str]) -> None:
    body, block = check_repeated_block("Cargo is ready.", "\n".join([SIGNATURE, *kept]))
    _assert_kept(body, block, *kept)


@pytest.mark.parametrize("line", [DRIVER_PHONE, "PO Box 1234", "PRO 123"])
def test_check_repeated_block_cuts_other_lines_mục_4_4(line: str) -> None:
    body, block = check_repeated_block("Cargo is ready.", f"{SIGNATURE}\n{line}")
    _assert_cut(body, block, line)

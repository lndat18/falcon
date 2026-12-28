"""Test tách khối chữ ký, khóa khối, kiểm tra trường và dòng chữ ký (`cleaning_spec.md`).

Dữ liệu bịa hoàn toàn.
"""

import pytest

from falcon.agent.cleaning.signature import (
    block_key,
    is_internal,
    signature_line,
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


# --- signature_line (mục 1, 9) ---

FULL = SignatureFields(
    name="M. Lopez",
    company="Zeta Freight LLC",
    address="12 Sample Road, Springfield, IL 60000",
    phone="555-010-2233",
)


def test_signature_line_external_format_and_header_name_mục_9() -> None:
    line = signature_line("Maria Lopez", MARIA, FULL, internal=False)
    assert line == (
        "Maria Lopez | Zeta Freight LLC | 12 Sample Road, Springfield, IL 60000 | 555-010-2233"
    )


def test_signature_line_skips_empty_parts_mục_9() -> None:
    fields = SignatureFields(phone="555-010-2233")
    assert signature_line("Maria Lopez", MARIA, fields, internal=False) == (
        "Maria Lopez | 555-010-2233"
    )


@pytest.mark.parametrize("fields", [None, FULL])
def test_signature_line_internal_is_name_only_mục_1(fields: SignatureFields | None) -> None:
    line = signature_line("Ann Smith", "ann@baylinkusa.com", fields, internal=True)
    assert line == "Ann Smith"


@pytest.mark.parametrize("header", ["", MARIA])
def test_signature_line_name_from_fields_when_header_has_none_mục_9(header: str) -> None:
    line = signature_line(header, MARIA, FULL, internal=False)
    assert line.split(" | ")[0] == "M. Lopez"


def test_signature_line_name_built_from_address_mục_9() -> None:
    fields = SignatureFields(company="Zeta Freight LLC")
    line = signature_line("", "maria.lopez@zeta.example", fields, internal=False)
    name, company = line.split(" | ")
    assert name.casefold() == "maria lopez"
    assert company == "Zeta Freight LLC"
    internal = signature_line("", "ann.smith@baylinkusa.com", None, internal=True)
    assert internal.casefold() == "ann smith"


@pytest.mark.parametrize("fields", [None, SignatureFields(), SignatureFields(name="Maria Lopez")])
def test_signature_line_external_without_fields_is_empty_mục_9(
    fields: SignatureFields | None,
) -> None:
    assert signature_line("Maria Lopez", MARIA, fields, internal=False) == ""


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

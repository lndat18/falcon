"""Test rút gọn chữ ký."""

from falcon.agent.extraction.signature import (
    extract_signature,
    format_signature,
    is_internal,
)

ANN_BLOCK = """Our office will be closed on Friday, December 25, 2026.
Thank you and Best regard,
Ann Smith (Ms)
Email: ops_01@baylinkusa.com
BAYLINK SHIPPING INC.
1 SAMPLE AVE, SUITE 100, Not a warehouse, please do not ship cargo to this address.
SPRINGFIELD, NY 10000 USA
Tel: 1-212-555-0100 (Office direct phone)
*** Notes: all air shipments will be subject to search and inspect. ***
"""

LAURA_BLOCK = """Laura Bennett, Warehousing Planner Coordinator
O: 312.555.0101
100 Example Parkway, Springfield, IL 60000
lbennett@acmegroup.com
"""


def test_internal_signature_drops_address() -> None:
    sig = extract_signature(ANN_BLOCK, "Ann - Baylink Logistics", "ops_01@baylinkusa.com")
    assert sig.company == "Baylink Shipping Inc."
    assert sig.phone == "1-212-555-0100"
    line = format_signature(sig, include_address=False)
    assert line == (
        "Ann - Baylink Logistics | Baylink Shipping Inc. | ops_01@baylinkusa.com | 1-212-555-0100"
    )


def test_external_signature_keeps_pickup_address() -> None:
    sig = extract_signature(LAURA_BLOCK, "Laura Bennett", "lbennett@acmegroup.com")
    assert sig.phone == "312.555.0101"
    assert sig.address == "100 Example Parkway, Springfield, IL 60000"
    assert sig.address in format_signature(sig, include_address=True)


def test_missing_fields_are_skipped() -> None:
    sig = extract_signature("Thanks", "", "bob@x.com")
    assert format_signature(sig, include_address=True) == "Bob | bob@x.com"


def test_is_internal() -> None:
    assert is_internal("Ab01@BaylinkUSA.com")
    assert not is_internal("laura@acmegroup.com")
    assert not is_internal("alexkimae@gmail.com")
    assert is_internal("alexkimae@gmail.com", frozenset({"alexkimae@gmail.com"}))


def test_company_cuts_trailing_codes_and_name_falls_back_to_address() -> None:
    block = "Alex Kim\nBAYLINK SHIPPING INC.  ~ IATA# 0000000/0000\nDirect #: (212)555-0102"
    sig = extract_signature(block, "alex.kim@baylinkusa.com", "alex.kim@baylinkusa.com")
    assert sig.name == "Alex Kim"
    assert sig.company == "Baylink Shipping Inc."
    assert sig.phone == "(212)555-0102"


def test_generic_words_do_not_count_as_company() -> None:
    sig = extract_signature("Shipping Hours    Receiving Hours", "Laura", "m@acme.com")
    assert sig.company is None

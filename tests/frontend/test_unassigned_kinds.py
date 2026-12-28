"""Unit cho `frontend/unassigned_kinds.py` (`weekly_spec.md` mục 3, 4)."""

import pytest

from falcon.frontend.unassigned_kinds import UnassignedKind, unassigned_kind


def test_kind_values() -> None:
    """Mục 3: sáu loại và giá trị chuỗi."""
    assert {k.value for k in UnassignedKind} == {
        "mawb",
        "trucking",
        "invoice",
        "verification",
        "out_of_office",
        "other",
    }


@pytest.mark.parametrize(
    ("subject", "kind"),
    [
        ("Your Verification Code", "verification"),
        ("One-Time passcode", "verification"),
        ("Login OTP: 1234", "verification"),
        ("otp", "verification"),
        ("Out of Office: back Monday", "out_of_office"),
        ("AUTOMATIC REPLY: hello", "out_of_office"),
        ("Invoice 4411", "invoice"),
        ("Monthly STATEMENT", "invoice"),
        ("999-12345678", "mawb"),
        ("999 12345678", "mawb"),
        ("99912345678", "mawb"),
        ("999-1234 5678", "mawb"),
        ("999 1234 5678", "mawb"),
        ("MAWB#999-12345678 docs", "mawb"),
        ("Status Message for load", "trucking"),
        ("Signed BOL attached", "trucking"),
        ("bol", "trucking"),
        ("Tracking PRO# 5512", "trucking"),
        ("Tracking pro #5512", "trucking"),
    ],
)
def test_kind_from_subject(subject: str, kind: str) -> None:
    """Mục 4: từng loại, không phân biệt hoa thường."""
    assert unassigned_kind(subject) == UnassignedKind(kind)


@pytest.mark.parametrize(
    "subject",
    [
        "",
        "Hello there",
        "Carbon footprint report",  # `otp` không phải từ riêng
        "Bolt order",  # `BOL` không phải từ riêng
        "Company symbol",
        "Big promo",
        "1999-12345678",  # dính chữ số phía trước
        "999-123456789",  # dính chữ số phía sau
        "999-1234567",  # thiếu chữ số
        "999-123 45678",  # chỉ được tách 4 4
        "ref 123456789012",
    ],
)
def test_kind_other(subject: str) -> None:
    """Mục 4: không khớp luật nào thì `other`."""
    assert unassigned_kind(subject) == UnassignedKind.OTHER


@pytest.mark.parametrize(
    ("subject", "kind"),
    [
        ("Automatic reply: your verification code", "verification"),
        ("Invoice verification code", "verification"),
        ("Out of office: invoice 12", "out_of_office"),
        ("Automatic reply: 999-12345678", "out_of_office"),
        ("Invoice for 999-12345678", "invoice"),
        ("Status message 999-12345678", "mawb"),
        ("BOL for 999-12345678", "mawb"),
    ],
)
def test_first_matching_row_wins(subject: str, kind: str) -> None:
    """Mục 4: dòng khớp đầu tiên trong bảng thắng."""
    assert unassigned_kind(subject) == UnassignedKind(kind)

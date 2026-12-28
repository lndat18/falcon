"""Đoán loại của email chưa có mã shipment từ subject, để lọc trên web (`weekly_spec.md` mục 4)."""

import re
from enum import StrEnum


class UnassignedKind(StrEnum):
    """Loại email rời; thứ tự khai báo là thứ tự nút lọc."""

    MAWB = "mawb"
    TRUCKING = "trucking"
    INVOICE = "invoice"
    VERIFICATION = "verification"
    OUT_OF_OFFICE = "out_of_office"
    OTHER = "other"


KIND_LABELS = {
    UnassignedKind.MAWB: "MAWB",
    UnassignedKind.TRUCKING: "Trucking",
    UnassignedKind.INVOICE: "Invoice",
    UnassignedKind.VERIFICATION: "Verification code",
    UnassignedKind.OUT_OF_OFFICE: "Out of office",
    UnassignedKind.OTHER: "Other",
}

# Luật khớp đầu tiên thắng: hóa đơn có số MAWB vẫn là hóa đơn.
_RULES = (
    (UnassignedKind.VERIFICATION, r"verification code|one-time|\bOTP\b"),
    (UnassignedKind.OUT_OF_OFFICE, r"out of office|automatic reply"),
    (UnassignedKind.INVOICE, r"invoice|statement"),
    (UnassignedKind.MAWB, r"(?<!\d)\d{3}[-\s]?\d{4}\s?\d{4}(?!\d)"),
    (UnassignedKind.TRUCKING, r"status message|\bBOL\b|\bPRO ?#"),
)
_PATTERNS = tuple((kind, re.compile(pattern, re.IGNORECASE)) for kind, pattern in _RULES)


def unassigned_kind(subject: str) -> UnassignedKind:
    """Loại của email theo subject; `OTHER` khi không khớp luật nào."""
    for kind, pattern in _PATTERNS:
        if pattern.search(subject):
            return kind
    return UnassignedKind.OTHER

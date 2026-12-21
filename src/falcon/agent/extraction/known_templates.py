"""Nhận ra phần thân thư là mẫu email cố định của Baylink và thu gọn thành một dòng đánh dấu.

Bảng câu hỏi pickup (mục A–J, loại khách, hướng dẫn SED) giống hệt nhau ở mọi shipment, nên
không cần đưa nguyên văn cho agent. Chỉ cần biết "đã hỏi những mục này".
"""

from falcon.agent.extraction.email_cleaner import normalize_line
from falcon.agent.templates import fixed_lines

MIN_TEMPLATE_COVERAGE = 0.8
"""Thư phải chứa ít nhất tỉ lệ này số dòng của mẫu mới coi là gửi theo mẫu."""

PICKUP_REQUEST_MARKER = (
    "[Mẫu PICK UP REQUEST: đã hỏi shipper các mục A) số kiện, B) cân nặng mỗi kiện, "
    "C) kích thước mỗi kiện, D) commodity, E) địa chỉ pickup, F) dock hours, G) người liên hệ, "
    "H) mã tham chiếu, I) chứng từ, J) dấu IPPC trên pallet gỗ; cùng loại khách hàng và yêu cầu "
    "điền SED]"
)


def collapse_pickup_request(body: str) -> str:
    """Thay các dòng thuộc mẫu pickup request bằng một dòng đánh dấu.

    Chỉ thu gọn khi thư chứa gần đủ mẫu (`MIN_TEMPLATE_COVERAGE`). Thư trả lời chỉ trích vài
    dòng của mẫu thì giữ nguyên, vì khi đó các dòng ấy thường đi kèm câu trả lời.

    Args:
        body: Phần viết mới của một email.

    Returns:
        Thân thư với đoạn mẫu thay bằng `PICKUP_REQUEST_MARKER`, hoặc nguyên văn nếu không khớp.

    """
    template = set(fixed_lines())
    lines = body.splitlines()
    matched = {normalize_line(line) for line in lines} & template
    if len(matched) < MIN_TEMPLATE_COVERAGE * len(template):
        return body

    kept: list[str] = []
    placed = False
    for line in lines:
        if normalize_line(line) in template:
            if not placed:
                kept.append(PICKUP_REQUEST_MARKER)
                placed = True
            continue
        kept.append(line)
    return _squeeze_blank_lines("\n".join(kept))


def _squeeze_blank_lines(text: str) -> str:
    lines: list[str] = []
    for line in text.splitlines():
        if line.strip() or (lines and lines[-1].strip()):
            lines.append(line.rstrip())
    return "\n".join(lines).strip()

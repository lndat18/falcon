"""Mẫu email "PICK UP REQUEST" hỏi shipper thông tin để sắp xếp pickup.

Có hai bản cùng nội dung: `pickup_request.md` (chữ thuần, dễ sửa và xem preview) và
`pickup_request.html` (giữ nguyên màu, cỡ chữ, in đậm của email gốc). Sửa chữ thì phải sửa cả
hai; test so khớp chữ của hai bản để không bị lệch. Mẫu chỉ gồm lời chào, dòng `CNEE` và bảng
câu hỏi; chữ ký và disclaimer do người gửi/hộp thư thêm vào, không nằm ở đây.

Quy ước trong file `.md`: hai dấu cách cuối dòng chỉ để preview xuống dòng (bị bỏ khi dựng
email); `![alt](tên_file)` là ảnh nằm cạnh file `.md`, cần đính kèm inline khi gửi.

Module này chỉ dựng bản nháp. Việc gửi email đi là hành động hướng ra ngoài nên cần người dùng
xác nhận trước khi gửi (xem CLAUDE.md).
"""

import html
import re
from pathlib import Path

from pydantic import BaseModel, Field

_TEMPLATE_DIR = Path(__file__).parent
_TEMPLATE_PATH = _TEMPLATE_DIR / "pickup_request.md"
_HTML_TEMPLATE_PATH = _TEMPLATE_DIR / "pickup_request.html"
_SUBJECT = "CNEE: {consignee} / PICK UP REQUEST / {shipment_code} / {route}"
_IMAGE_LINE = re.compile(r"^!\[[^\]]*\]\((?P<name>[^)\s]+)\)$")


class EmailDraft(BaseModel):
    """Bản nháp email chưa gửi."""

    subject: str
    body: str = Field(description="Chữ thuần; chỗ có ảnh là dòng `[[IMAGE: tên_file]]`.")
    html: str = Field(description="Bản HTML giữ định dạng; ảnh inline trỏ tới `cid:<tên_file>`.")
    inline_images: dict[str, Path] = Field(
        default_factory=dict, description="Tên ảnh trong body → đường dẫn file."
    )


def render_pickup_request(
    recipient_name: str, consignee: str, shipment_code: str, route: str
) -> EmailDraft:
    """Điền mẫu pickup request thành bản nháp email.

    Args:
        recipient_name: Tên người nhận ở lời chào, ví dụ "Maria".
        consignee: Tên consignee, ví dụ "Kaapi Machines".
        shipment_code: Mã shipment, ví dụ "AE-49471".
        route: Tuyến bay trong subject, ví dụ "ORD-BOM".

    Returns:
        `EmailDraft` gồm subject, body (chữ thuần), html và các ảnh inline.

    """
    lines: list[str] = []
    images: dict[str, Path] = {}
    for raw in _TEMPLATE_PATH.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        match = _IMAGE_LINE.match(line)
        if match:
            name = match["name"]
            images[name] = _TEMPLATE_DIR / name
            line = f"[[IMAGE: {name}]]"
        lines.append(line)
    body = "\n".join(lines).strip().format(recipient_name=recipient_name, consignee=consignee)
    subject = _SUBJECT.format(consignee=consignee, shipment_code=shipment_code, route=route)
    return EmailDraft(
        subject=subject,
        body=body,
        html=_render_html(recipient_name, consignee, images),
        inline_images=images,
    )


def fixed_lines() -> list[str]:
    """Các dòng cố định của mẫu (không gồm lời chào, dòng CNEE, ảnh, dòng trống).

    Dùng để nhận ra một email đã gửi theo mẫu này khi tiền xử lý. Dòng được chuẩn hóa khoảng
    trắng cho khớp với thân thư thật.

    Returns:
        Danh sách dòng đã gộp khoảng trắng.

    """
    lines: list[str] = []
    for raw in _TEMPLATE_PATH.read_text(encoding="utf-8").splitlines():
        line = " ".join(raw.replace("\xa0", " ").split())
        if line and "{" not in line and not _IMAGE_LINE.match(line):
            lines.append(line)
    return lines


def _render_html(recipient_name: str, consignee: str, images: dict[str, Path]) -> str:
    text = _HTML_TEMPLATE_PATH.read_text(encoding="utf-8")
    text = text.replace("{{recipient_name}}", html.escape(recipient_name))
    text = text.replace("{{consignee}}", html.escape(consignee))
    for name in images:
        text = text.replace(f'src="{name}"', f'src="cid:{name}"')
    return text

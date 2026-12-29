"""Làm sạch thân email: tách thư cũ được trích dẫn và bỏ chữ ký lặp lại.

Trên lô AE-49471 (51 email), thân thư gốc ~1,17 triệu ký tự nhưng phần viết mới chỉ ~101 nghìn;
phần còn lại là thư cũ bị trích dẫn lại ở mỗi lần trả lời. Chữ ký và disclaimer chiếm
khoảng 3/4 phần viết mới.

Nguyên tắc: không làm mất thông tin. Phần bị cắt vẫn được giữ nếu nó chưa từng xuất hiện ở
email nào trước đó (xem `thread_builder`), vì thư gốc có thể không nằm trong DB.
"""

import re
from collections.abc import Iterable

MIN_SIGNATURE_REPEATS = 3
"""Dòng cuối thư lặp ở từng này email của cùng một người gửi thì coi là chữ ký."""

_HEADER_LOOKAHEAD = 5

_FROM_HEADER = re.compile(r"^\s*(?:From|发件人|De)\s*[:：]", re.IGNORECASE)
_HEADER_FIELD = re.compile(r"^\s*(?:Sent|Date|To|Subject|发送时间|收件人)\s*[:：]", re.IGNORECASE)
_ANY_HEADER = re.compile(
    r"^\s*(?:From|Sent|Date|To|Cc|Bcc|Subject|发件人|发送时间|收件人|抄送|主题)\s*[:：]",
    re.IGNORECASE,
)
# Không neo cuối dòng: có webmail viết dính `From: ...` ngay sau dấu gạch.
_ORIGINAL_MESSAGE = re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}", re.IGNORECASE)
_UNDERSCORE_RULE = re.compile(r"^\s*_{10,}\s*$")
_ON_DATE_LINE = re.compile(r"^\s*On\s.{5,}", re.IGNORECASE)
_WROTE_END = re.compile(r"wrote:\s*$", re.IGNORECASE)
_WEBMAIL_SENDER = re.compile(r"^\s*Sender\s*:", re.IGNORECASE)
_SEND_TIME = re.compile(r"^\s*Send Time\s*:", re.IGNORECASE)
_MEDIA_REF = re.compile(r"\[(?:cid|image):[^\]]*\]", re.IGNORECASE)
_RULER = re.compile(r"^\s*[*=\-]{4,}\s*$")
_LINK_TARGET = re.compile(r"<(?:https?://|mailto:)[^<>]*>", re.IGNORECASE)
_DISCLAIMER_START = re.compile(
    r"has no intention to change our bank accounts"
    r"|^[*\s]*All services and transactions are subject to"
    r"|^[*\s]*The information contained in this e-?mail\b"
    r"|^[*\s]*Any shipments destined to the following countries\b"
    r"|^\s*Member of\b[^.!?]{0,120}?\bNetworks?\b"
    r"|^[*\s]*Warning\s*[:：]\s*The information contained in this message\b"
    r"|^[*\s]*Notes\s*[:：]\s*all air shipments will be subject to search and inspect\b"
    r"|\bHas anyone from\b.{1,60}?\bimpressed you\b"
    r"|\bThis e-?mail\b[^.!?]{0,120}?\bconfidential"
    r"|\b(?:This e-?mail|The contents of this e-?mail)\b[^.!?]{0,120}?"
    r"\b(?:is|are) intended (?:only|solely) for\b"
    r"|CONFIDENTIALITY NOTICE"
    r"|We highly recommend you/your customer to purchase cargo insurance"
    r"|Our office will be closed\b.{0,80}?\bin observance of\b",
    re.IGNORECASE,
)
_QUOTE_PREFIX = re.compile(r"^(?:>\s*)+")


def normalize_line(line: str) -> str:
    """Chuẩn hóa một dòng để so sánh: bỏ dấu `>` trích dẫn, gộp khoảng trắng và nbsp."""
    cleaned = _QUOTE_PREFIX.sub("", line.strip())
    return " ".join(cleaned.replace("\xa0", " ").split())


def strip_media_refs(body: str) -> str:
    """Bỏ mã ảnh `[cid:...]`, `[image: ...]`; mã khác nhau ở mỗi email nên phải bỏ trước."""
    lines = []
    for line in body.splitlines():
        cleaned = _MEDIA_REF.sub("", line)
        lines.append(cleaned if cleaned.strip() else "")
    return "\n".join(lines)


def strip_link_targets(body: str) -> str:
    """Bỏ đích link `<http...>`, `<mailto:...>` (kể cả xuống dòng giữa link), giữ chữ đứng trước."""
    return _LINK_TARGET.sub("", body)


def strip_disclaimers(body: str) -> str:
    """Bỏ các đoạn khuyến cáo đã biết và dòng kẻ; đoạn kết thúc ở dòng trống hoặc dòng kẻ."""
    kept: list[str] = []
    skipping = False
    lines = body.splitlines()
    for index, line in enumerate(lines):
        if _RULER.match(line):
            skipping = False
            continue
        if not line.strip():
            skipping = False
        elif skipping or _starts_disclaimer(lines, index):
            skipping = True
            continue
        kept.append(line)
    return "\n".join(kept)


def _starts_disclaimer(lines: list[str], index: int) -> bool:
    """Dòng mở đầu đoạn đã biết; câu mở đầu có thể bị xuống dòng giữa chừng."""
    if _DISCLAIMER_START.search(lines[index]):
        return True
    following = lines[index + 1] if index + 1 < len(lines) else ""
    joined = f"{lines[index]} {following}"
    return bool(_DISCLAIMER_START.search(joined)) and not _DISCLAIMER_START.search(following)


def is_header_line(line: str) -> bool:
    """Dòng header của thư trích dẫn (`From:`, `Sent:`, `To:`, `Cc:`, `Subject:`...)."""
    return bool(_ANY_HEADER.match(line.strip().lstrip(">").strip()))


def split_reply(body: str) -> tuple[str, str]:
    """Tách thân thư thành phần viết mới và phần thư cũ được trích dẫn.

    Điểm cắt là dòng đầu tiên trông như mở đầu của thư trích dẫn: `-----Original Message-----`,
    dòng gạch dưới của Outlook, `From:` kèm `Sent:`/`To:`..., `On ... wrote:` hoặc dòng bắt
    đầu bằng `>`.

    Args:
        body: Thân thư dạng chữ thuần.

    Returns:
        `(new, quoted)`: `quoted` rỗng nếu không thấy điểm cắt.

    """
    lines = body.splitlines()
    for index in range(len(lines)):
        if _starts_quoted_block(lines, index):
            return "\n".join(lines[:index]), "\n".join(lines[index:])
    return body, ""


def _starts_quoted_block(lines: list[str], index: int) -> bool:
    line = lines[index]
    if line.lstrip().startswith(">") or _ORIGINAL_MESSAGE.match(line):
        return True
    if _UNDERSCORE_RULE.match(line):
        return True
    following = lines[index + 1 : index + 1 + _HEADER_LOOKAHEAD]
    if _FROM_HEADER.match(line):
        # Phải kèm Sent/To/Subject, tránh cắt nhầm chữ "From:" nằm trong nội dung thư.
        return any(_HEADER_FIELD.match(nxt) for nxt in following)
    if _WEBMAIL_SENDER.match(line):
        return any(_SEND_TIME.match(nxt) for nxt in following)
    if _ON_DATE_LINE.match(line):
        # "On <ngày> <tên>" và "wrote:" có thể bị ngắt dòng.
        if _WROTE_END.search(line) or (following and _WROTE_END.search(following[0])):
            return True
        # Ngắt xa hơn thì dòng "On" phải có ngày giờ, để không cắt nhầm câu văn.
        if any(char.isdigit() for char in line):
            filled = [nxt for nxt in lines[index + 1 :] if nxt.strip()]
            return any(_WROTE_END.search(nxt) for nxt in filled[:2])
    return False


def find_repeated_lines(
    bodies: Iterable[str], min_repeats: int = MIN_SIGNATURE_REPEATS
) -> set[str]:
    """Tìm các dòng (đã chuẩn hóa) xuất hiện trong ít nhất `min_repeats` thân thư khác nhau.

    Args:
        bodies: Phần viết mới của các email cùng một người gửi.
        min_repeats: Số email tối thiểu để một dòng tính là lặp.

    Returns:
        Tập dòng lặp, thường là chữ ký, disclaimer và thông báo nghỉ lễ.

    """
    counts: dict[str, int] = {}
    for body in bodies:
        for line in {normalize_line(raw) for raw in body.splitlines()} - {""}:
            counts[line] = counts.get(line, 0) + 1
    return {line for line, count in counts.items() if count >= min_repeats}


def split_trailing_repeats(body: str, repeated: set[str]) -> tuple[str, str]:
    """Tách khối dòng lặp ở cuối thân thư (chữ ký) khỏi phần thân.

    Chỉ cắt từ cuối lên cho tới dòng đầu tiên không lặp. Dòng lặp ở giữa thư (ví dụ nhãn
    "Pallet # 1" của mẫu câu hỏi) không bị đụng tới, nếu không các giá trị đi kèm sẽ mất nhãn.

    Args:
        body: Phần viết mới của một email.
        repeated: Kết quả của `find_repeated_lines` cho người gửi đó.

    Returns:
        `(content, signature_block)`: thân thư đã bỏ chữ ký, và khối chữ ký đã cắt (có thể rỗng).

    """
    lines = body.splitlines()
    cut = len(lines)
    while cut > 0:
        normalized = normalize_line(lines[cut - 1])
        if normalized and normalized not in repeated:
            break
        cut -= 1
    return "\n".join(lines[:cut]).strip(), "\n".join(lines[cut:]).strip()


def strip_trailing_repeats(body: str, repeated: set[str]) -> str:
    """Bỏ khối chữ ký lặp ở cuối thân thư; xem `split_trailing_repeats`."""
    return split_trailing_repeats(body, repeated)[0]

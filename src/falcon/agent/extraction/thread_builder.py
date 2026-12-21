"""Dựng input đưa cho agent trích xuất từ toàn bộ email của một shipment.

Các bước: sắp email cũ → mới (để thư đính chính nằm sau thư bị đính chính), cắt thư cũ bị
trích dẫn, bỏ chữ ký lặp lại, liệt kê file chứng từ. Kết quả là `ExtractionInput`, gọi
`render()` để lấy chuỗi đưa vào prompt.
"""

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from falcon.agent.extraction.email_cleaner import (
    find_repeated_lines,
    is_header_line,
    normalize_line,
    split_reply,
    split_trailing_repeats,
)
from falcon.agent.extraction.known_templates import collapse_pickup_request
from falcon.agent.extraction.signature import (
    extract_signature,
    format_signature,
    is_internal,
)
from falcon.backend.shipments import EmailView, ShipmentDetail
from falcon.backend.shipments.parties import (
    Channel,
    Direction,
    PartyDirectory,
    group_email,
    load_party_directory,
)
from falcon.backend.shipments.threads import group_threads

_EPOCH = datetime.min.replace(tzinfo=UTC)


class CleanEmail(BaseModel):
    """Một email đã làm sạch."""

    id: int
    sender: str
    recipients: list[str] = Field(
        default_factory=list, description="Người nhận (To), dạng `địa_chỉ [kênh]`."
    )
    sent_at: datetime | None
    subject: str
    channel: Channel | None = Field(
        default=None,
        description="Nhóm của chính email này (From/To/Cc); None nếu chưa rõ hoặc xung đột.",
    )
    thread: int = Field(default=0, description="Số thứ tự thread trong shipment (từ 1).")
    direction: Direction = Direction.IN
    body: str
    signature: str = Field(
        default="", description="Chữ ký rút gọn một dòng: tên, công ty, email, điện thoại."
    )
    quoted_extra: str = Field(
        default="",
        description="Thư cũ được trích dẫn mà email nào trước đó cũng không có (thư gốc ngoài DB).",
    )
    documents: list[str] = Field(
        default_factory=list,
        description="Tên file chứng từ mới (không phải ảnh, chưa gặp trước đó).",
    )


class ThreadSummary(BaseModel):
    """Tóm tắt một thread để đưa vào prompt."""

    index: int
    root_email_id: int
    email_count: int


class ExtractionInput(BaseModel):
    """Toàn bộ input của một lần trích xuất, email xếp cũ → mới."""

    code: str
    emails: list[CleanEmail]
    threads: list[ThreadSummary] = Field(default_factory=list)

    def render(self) -> str:
        """Dựng chuỗi văn bản đưa vào prompt của agent."""
        parts = [f'<shipment code="{self.code}" emails="{len(self.emails)}" order="oldest_first">']
        for thread in self.threads:
            parts.append(
                f'<thread index="{thread.index}" '
                f'root_email="{thread.root_email_id}" emails="{thread.email_count}"/>'
            )
        for email in self.emails:
            parts.append(render_email(email))
        parts.append("</shipment>")
        return "\n".join(parts)


def build_extraction_input(
    shipment: ShipmentDetail,
    internal_addresses: frozenset[str] = frozenset(),
    parties: PartyDirectory | None = None,
) -> ExtractionInput:
    """Làm sạch các email của shipment thành input cho agent.

    Args:
        shipment: Shipment kèm toàn bộ email, đọc từ `ShipmentRepository`.
        internal_addresses: Địa chỉ riêng lẻ của nhân viên Baylink không thuộc domain
            `baylinkusa.com` (ví dụ Gmail), để bỏ địa chỉ trong chữ ký của họ.
        parties: Bảng tra kênh; mặc định đọc từ `config/parties.toml`.

    Returns:
        `ExtractionInput` với email xếp cũ → mới. Chữ ký ở cuối mỗi thư được rút thành một
        dòng (xem `signature`); thư không có khối chữ ký lặp lại thì để nguyên.

    """
    directory = parties if parties is not None else load_party_directory()
    emails = sorted(shipment.emails, key=lambda e: (e.sent_at or _EPOCH, e.id))
    threads = group_threads(emails)
    thread_of = {e.id: t.index for t in threads for e in t.emails}
    splits = [split_reply(email.body_text) for email in emails]

    new_bodies_by_sender: dict[str, list[str]] = {}
    for email, (new, _) in zip(emails, splits, strict=True):
        new_bodies_by_sender.setdefault(_sender_key(email), []).append(new)
    repeated_by_sender = {
        sender: find_repeated_lines(bodies) for sender, bodies in new_bodies_by_sender.items()
    }

    seen_lines: set[str] = set()
    seen_documents: set[tuple[str, int]] = set()
    cleaned: list[CleanEmail] = []
    for email, (new, quoted) in zip(emails, splits, strict=True):
        sender = _sender_key(email)
        seen_lines.update(normalize_line(line) for line in new.splitlines())
        body, block = split_trailing_repeats(new, repeated_by_sender[sender])
        signature = _compact_signature(block, email, internal_addresses)
        group = group_email(email, directory)
        cleaned.append(
            CleanEmail(
                id=email.id,
                sender=email.from_addr,
                recipients=[_describe_address(a, directory) for a in email.to_addrs],
                sent_at=email.sent_at,
                subject=email.subject,
                channel=group.group,
                thread=thread_of[email.id],
                direction=group.direction,
                body=collapse_pickup_request(body),
                signature=signature,
                quoted_extra=_novel_quoted_lines(quoted, seen_lines),
                documents=_new_documents(email, seen_documents),
            )
        )
    summaries = [
        ThreadSummary(index=t.index, root_email_id=t.root.id, email_count=len(t.emails))
        for t in threads
    ]
    return ExtractionInput(code=shipment.code, emails=cleaned, threads=summaries)


def _describe_address(address: str, directory: PartyDirectory) -> str:
    channel = directory.channel_of(address)
    return f"{address} [{channel.value if channel else 'unknown'}]"


def _compact_signature(block: str, email: EmailView, internal_addresses: frozenset[str]) -> str:
    if not block:
        return ""
    signature = extract_signature(block, email.from_name, email.from_addr)
    internal = is_internal(email.from_addr, internal_addresses)
    return format_signature(signature, include_address=not internal)


def _sender_key(email: EmailView) -> str:
    return email.from_addr.strip().lower()


def _novel_quoted_lines(quoted: str, seen_lines: set[str]) -> str:
    """Giữ các dòng trích dẫn chưa từng xuất hiện; ghi nhận chúng để lần sau không lặp lại.

    Header (`From:`, `Date:`...) không nằm trong thân thư nào nên luôn "chưa thấy". Nếu ngoài
    header không còn dòng nội dung mới thì trả chuỗi rỗng, vì thư gốc đã có ở email trước.
    """
    kept: list[str] = []
    for raw in quoted.splitlines():
        line = normalize_line(raw)
        if line and line not in seen_lines:
            seen_lines.add(line)
            kept.append(line)
    if all(is_header_line(line) for line in kept):
        return ""
    return "\n".join(kept)


def _new_documents(email: EmailView, seen_documents: set[tuple[str, int]]) -> list[str]:
    """Liệt kê file không phải ảnh, bỏ file đã gặp (cùng tên và dung lượng) ở email trước.

    Ảnh bị bỏ vì chủ yếu là logo trong chữ ký; agent chưa đọc được nội dung ảnh.
    """
    names: list[str] = []
    for attachment in email.attachments:
        if attachment.content_type.startswith("image/"):
            continue
        name = normalize_line(attachment.filename)
        key = (name, attachment.size_bytes)
        if key not in seen_documents:
            seen_documents.add(key)
            names.append(name)
    return names


def render_email(email: CleanEmail) -> str:
    """Dựng một email đã làm sạch thành khối văn bản `<email …>` để đưa cho LLM.

    Args:
        email: Email đã qua tiền xử lý.

    Returns:
        Chuỗi gồm header (kênh, hướng, người gửi, subject), thân thư và chữ ký rút gọn.

    """
    sent = _format_time(email.sent_at)
    subject = email.subject.replace('"', "'")
    channel = email.channel.value if email.channel else "unknown"
    header = (
        f'<email id="{email.id}" thread="{email.thread}" channel="{channel}" '
        f'direction="{email.direction.value}" '
        f'from="{email.sender}" sent="{sent}" subject="{subject}"'
    )
    if email.recipients:
        header += f' to="{"; ".join(email.recipients)}"'
    if email.documents:
        header += f' documents="{"; ".join(email.documents)}"'
    lines = [header + ">", email.body or "(không có nội dung mới)"]
    if email.signature:
        lines.append(f"-- {email.signature}")
    if email.quoted_extra:
        lines += ["[thư cũ được trích dẫn, chưa thấy ở email nào trước đó]", email.quoted_extra]
    lines.append("</email>")
    return "\n".join(lines)


def _format_time(sent_at: datetime | None) -> str:
    if sent_at is None:
        return "unknown"
    return sent_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")

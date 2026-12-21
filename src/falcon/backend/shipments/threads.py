"""Ghép email của một shipment thành thread (chuỗi reply).

Thread ghép bằng `References` / `In-Reply-To`, chỉ trong phạm vi một shipment. Nhóm (party)
được gán riêng cho từng email bằng `parties.group_email`, không thừa kế theo thread. Toàn bộ là
hàm thuần, không I/O. Xem `threading_spec.md`.
"""

from datetime import UTC, datetime

from pydantic import BaseModel, Field

from falcon.backend.shipments.models import EmailView
from falcon.backend.shipments.parties import PartyDirectory, group_email

_EPOCH = datetime.min.replace(tzinfo=UTC)


class EmailThread(BaseModel):
    """Một thread trong shipment."""

    key: str = Field(description="Message-id của thư gốc, hoặc `id:<email.id>`.")
    index: int = Field(description="1-based, theo thời gian thư gốc.")
    root: EmailView = Field(description="Thư gốc của thread.")
    root_in_db: bool = Field(
        description="False: thư gốc thật không có trong DB, `root` là email sớm nhất."
    )
    emails: list[EmailView] = Field(description="Cũ → mới, gồm cả root nếu `root_in_db`.")


def _sort_key(email: EmailView) -> tuple[datetime, int]:
    return (email.sent_at or _EPOCH, email.id)


def _identity(email: EmailView) -> str:
    # Thư thiếu message-id không được gom chung với nhau.
    return email.message_id or f"id:{email.id}"


def _raw_key(email: EmailView) -> str:
    if email.reference_ids:
        return email.reference_ids[0]
    return email.in_reply_to or _identity(email)


def _resolve_key(email: EmailView, by_identity: dict[str, EmailView]) -> str:
    """Đi theo chuỗi khóa thô tới thư gốc; header vòng lặp dừng ở khóa nhỏ nhất của vòng."""
    path: list[str] = []
    key = _raw_key(email)
    while True:
        if key in path:
            return min(path[path.index(key) :])
        target = by_identity.get(key)
        if target is None or _raw_key(target) == key:
            return key
        path.append(key)
        key = _raw_key(target)


def group_threads(emails: list[EmailView]) -> list[EmailThread]:
    """Ghép email thành thread theo header reply.

    Args:
        emails: Mọi email của một shipment (thứ tự tùy ý).

    Returns:
        Các thread sắp theo thời gian thư gốc, `index` từ 1. Mỗi email thuộc đúng một thread.

    """
    ordered = sorted(emails, key=_sort_key)
    by_identity = {_identity(e): e for e in reversed(ordered)}  # trùng định danh: giữ email sớm
    groups: dict[str, list[EmailView]] = {}
    for email in ordered:
        groups.setdefault(_resolve_key(email, by_identity), []).append(email)

    drafts: list[tuple[str, EmailView, bool, list[EmailView]]] = []
    for key, members in groups.items():
        root = next((e for e in members if _identity(e) == key), None)
        drafts.append((key, root or members[0], root is not None, members))
    drafts.sort(key=lambda draft: _sort_key(draft[1]))

    threads: list[EmailThread] = []
    for index, (key, root, in_db, members) in enumerate(drafts, start=1):
        threads.append(
            EmailThread(
                key=key,
                index=index,
                root=root,
                root_in_db=in_db,
                emails=members,
            )
        )
    return threads


def _format_time(value: datetime | None) -> str:
    return "unknown" if value is None else value.astimezone(UTC).strftime("%Y-%m-%d %H:%M")


def _describe(email: EmailView, directory: PartyDirectory) -> str:
    group = group_email(email, directory)
    label = group.group.value if group.group else group.status.value
    return (
        f"#{email.id} {_format_time(email.sent_at)}  [{label}]  {email.from_addr} -> "
        + ", ".join(email.to_addrs)
    )


def format_thread_report(code: str, threads: list[EmailThread], directory: PartyDirectory) -> str:
    """Dựng báo cáo thread để người dùng đối chiếu bằng mắt (không in thân thư).

    Args:
        code: Mã shipment.
        threads: Kết quả `group_threads`.
        directory: Bảng tra nhóm, để ghi nhóm của từng email.

    Returns:
        Chuỗi nhiều dòng; giờ theo UTC. Mỗi email kèm nhóm riêng của nó (`unknown`/`conflict`
        khi chưa xác định), kèm dòng địa chỉ chưa có trong parties.toml nếu có.

    """
    emails = [e for t in threads for e in t.emails]
    lines = [f"{code}: {len(threads)} thread, {len(emails)} email"]
    for thread in threads:
        root_note = "Gốc" if thread.root_in_db else "Gốc (không có trong DB, dùng email sớm nhất)"
        lines += [
            "",
            f"[{thread.index}] {len(thread.emails)} email",
            f"    {root_note}: #{thread.root.id}",
        ]
        for email in thread.emails:
            lines.append(f'    {_describe(email, directory)}  "{email.subject}"')
            unknown = group_email(email, directory).unknown_addresses
            if unknown:
                lines.append(f"        Địa chỉ chưa có trong parties.toml: {', '.join(unknown)}")
    missing = sum(1 for e in emails if e.reference_ids is None)
    if missing:
        lines += [
            "",
            f"Cảnh báo: {missing} email chưa có header thread, "
            "chạy `falcon mail backfill-thread-headers`.",
        ]
    return "\n".join(lines)

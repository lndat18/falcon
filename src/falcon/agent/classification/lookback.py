"""Tìm các email liền trước một email để LLM đọc lùi (`classification_spec_v3.md` mục 4).

Email liền trước của X, theo thứ tự ưu tiên: email cha theo `In-Reply-To` trong cùng shipment; rồi
email ngay trước X theo `(sent_at, id)` trong cùng thread; rồi email ngay trước X trong cả shipment.
Chỉ 40% email có header reply nên hai luật sau quyết định phần lớn các lần lùi. Hàm thuần.
"""

from datetime import UTC, datetime

from falcon.backend.shipments.models import EmailView
from falcon.backend.shipments.threads import group_threads

MAX_LOOKBACK = 3
"""Số email lùi tối đa cho một email."""

_EPOCH = datetime.min.replace(tzinfo=UTC)


def lookback_chain(
    email: EmailView, emails: list[EmailView], limit: int = MAX_LOOKBACK
) -> list[EmailView]:
    """Các email liền trước `email`, gần nhất trước.

    Chuỗi lặp luật "email liền trước" bắt đầu từ email vừa lùi tới; dừng khi đủ `limit`, khi hết
    email trước, hoặc khi chỉ còn email đã có trong chuỗi (header vòng lặp).

    Args:
        email: Email đang xét.
        emails: Mọi email của shipment (gồm cả `email`), thứ tự tùy ý; không bị sửa.
        limit: Số email lùi tối đa.

    Returns:
        Tối đa `limit` email, không lặp, không chứa `email`.

    """
    ordered = sorted(emails, key=_sort_key)
    position = {e.id: i for i, e in enumerate(ordered)}
    by_message_id = {e.message_id: e for e in reversed(ordered) if e.message_id}
    thread_of: dict[int, list[EmailView]] = {}
    for thread in group_threads(ordered):
        for member in thread.emails:
            thread_of[member.id] = thread.emails

    chain: list[EmailView] = []
    visited = {email.id}
    current = email
    while len(chain) < limit:
        previous = _previous(current, ordered, position, by_message_id, thread_of, visited)
        if previous is None:
            break
        chain.append(previous)
        visited.add(previous.id)
        current = previous
    return chain


def _previous(
    email: EmailView,
    ordered: list[EmailView],
    position: dict[int, int],
    by_message_id: dict[str, EmailView],
    thread_of: dict[int, list[EmailView]],
    visited: set[int],
) -> EmailView | None:
    parent = by_message_id.get(email.in_reply_to or "")
    if parent is not None and parent.id not in visited:
        return parent
    before = position[email.id]
    same_thread = {e.id for e in thread_of.get(email.id, [])}
    for pool in (same_thread, None):  # luật 2 rồi luật 3
        for candidate in reversed(ordered[:before]):
            in_pool = pool is None or candidate.id in pool
            if in_pool and candidate.id not in visited:
                return candidate
    return None


def _sort_key(email: EmailView) -> tuple[datetime, int]:
    return (email.sent_at or _EPOCH, email.id)

"""Gom danh sách theo tuần (thứ Hai đến Chủ nhật, giờ local của máy chạy web); `weekly_spec.md`."""

from collections.abc import Callable, Sequence
from datetime import date, datetime, time, timedelta
from typing import NamedTuple

_WEEK = timedelta(days=7)


class WeekGroup[T](NamedTuple):
    """Các mục cùng một tuần; `label` không kèm số lượng."""

    label: str
    items: list[T]
    open: bool


def week_start(day: date) -> date:
    """Thứ Hai của tuần chứa `day`."""
    return day - timedelta(days=day.weekday())


def week_bounds(monday: date) -> tuple[datetime, datetime]:
    """Đầu tuần và đầu tuần kế tiếp, 00:00 giờ local (tuần đổi giờ vẫn đúng 7 ngày lịch)."""
    start = datetime.combine(monday, time.min).astimezone()
    return start, datetime.combine(monday + _WEEK, time.min).astimezone()


def week_label(monday: date | None, today: date) -> str:
    """Nhãn tuần, ví dụ `Last week · 21/12 – 27/12`; `None` là `No date`."""
    if monday is None:
        return "No date"
    sunday = monday + timedelta(days=6)
    short = f"{monday:%d/%m} – {sunday:%d/%m}"
    current = week_start(today)
    if monday == current:
        return f"This week · {short}"
    if monday == current - _WEEK:
        return f"Last week · {short}"
    if monday.year != today.year:
        return f"Week {monday:%d/%m/%Y} – {sunday:%d/%m/%Y}"
    return f"Week {short}"


def group_by_week[T](
    items: Sequence[T],
    today: date,
    sent_at: Callable[[T], datetime | None],
    *,
    open_all: bool = False,
) -> list[WeekGroup[T]]:
    """Gom các mục liên tiếp cùng tuần, giữ nguyên thứ tự đầu vào.

    Args:
        items: Mục đã sắp mới nhất trước, mục thiếu ngày ở cuối.
        today: Ngày hiện tại (local).
        sent_at: Lấy thời điểm của một mục.
        open_all: Mở mọi nhóm (khi đang lọc).

    Returns:
        Các nhóm; mở sẵn tuần này và tuần trước, hoặc nhóm đầu khi không có hai tuần đó.

    """
    weeks: list[tuple[date | None, list[T]]] = []
    for item in items:
        sent = sent_at(item)
        monday = week_start(sent.astimezone().date()) if sent else None
        if weeks and weeks[-1][0] == monday:
            weeks[-1][1].append(item)
        else:
            weeks.append((monday, [item]))
    current = week_start(today)
    recent = {current, current - _WEEK}
    has_recent = any(monday in recent for monday, _ in weeks)
    return [
        WeekGroup(
            week_label(monday, today),
            group,
            open_all or monday in recent or (index == 0 and not has_recent),
        )
        for index, (monday, group) in enumerate(weeks)
    ]

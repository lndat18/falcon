"""Unit cho `frontend/weekly.py` (`weekly_spec.md` mục 2, 3)."""

import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime

import pytest

from falcon.frontend.weekly import (
    WeekGroup,
    group_by_week,
    week_bounds,
    week_label,
    week_start,
)

TODAY = date(2026, 12, 28)  # thứ Hai


@dataclass(frozen=True)
class Item:
    id: int
    sent_at: datetime | None


def _noon(year: int, month: int, day: int) -> datetime:
    """12:00 giờ local: cùng một ngày local trên mọi múi giờ của máy."""
    return datetime(year, month, day, 12).astimezone()


def _set_tz(monkeypatch: pytest.MonkeyPatch, name: str) -> Iterator[None]:
    with monkeypatch.context() as patch:
        patch.setenv("TZ", name)
        time.tzset()
        yield
    time.tzset()


@pytest.fixture
def vietnam_tz(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield from _set_tz(monkeypatch, "Asia/Ho_Chi_Minh")


@pytest.fixture
def chicago_tz(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield from _set_tz(monkeypatch, "America/Chicago")


def _shape(groups: list[WeekGroup[Item]]) -> list[tuple[str, list[int], bool]]:
    return [(g.label, [i.id for i in g.items], g.open) for g in groups]


@pytest.mark.parametrize(
    ("day", "monday"),
    [
        (date(2026, 12, 28), date(2026, 12, 28)),
        (date(2026, 12, 31), date(2026, 12, 28)),
        (date(2027, 1, 1), date(2026, 12, 28)),
        (date(2027, 1, 3), date(2026, 12, 28)),
        (date(2027, 1, 4), date(2027, 1, 4)),
    ],
)
def test_week_start_is_monday(day: date, monday: date) -> None:
    """Mục 2: tuần từ thứ Hai đến Chủ nhật, kể cả khi qua năm."""
    assert week_start(day) == monday


@pytest.mark.parametrize(
    ("monday", "today", "label"),
    [
        (date(2026, 12, 28), TODAY, "This week · 28/12 – 03/01"),
        (date(2026, 12, 28), date(2027, 1, 3), "This week · 28/12 – 03/01"),
        (date(2026, 12, 21), TODAY, "Last week · 21/12 – 27/12"),
        (date(2026, 12, 21), date(2027, 1, 3), "Last week · 21/12 – 27/12"),
        (date(2026, 12, 14), TODAY, "Week 14/12 – 20/12"),
        (date(2025, 12, 15), TODAY, "Week 15/12/2025 – 21/12/2025"),
        (date(2025, 12, 29), TODAY, "Week 29/12/2025 – 04/01/2026"),
        # Hai tuần đầu không thêm năm dù thứ Hai khác năm với hôm nay.
        (date(2026, 12, 28), date(2027, 1, 1), "This week · 28/12 – 03/01"),
        (date(2026, 12, 28), date(2027, 1, 6), "Last week · 28/12 – 03/01"),
        (date(2026, 12, 21), date(2027, 1, 1), "Last week · 21/12 – 27/12"),
        (date(2026, 12, 21), date(2027, 1, 6), "Week 21/12/2026 – 27/12/2026"),
        (None, TODAY, "No date"),
    ],
)
def test_week_label(monday: date | None, today: date, label: str) -> None:
    """Mục 2: bảng nhãn."""
    assert week_label(monday, today) == label


def test_week_bounds_are_local_midnights(vietnam_tz: None) -> None:
    """Mục 3: 00:00 local thứ Hai đến 00:00 local thứ Hai kế."""
    start, end = week_bounds(date(2026, 12, 28))

    assert start == datetime(2026, 12, 27, 17, 0, tzinfo=UTC)
    assert end == datetime(2027, 1, 3, 17, 0, tzinfo=UTC)


def test_week_bounds_across_dst_change(chicago_tz: None) -> None:
    """Mục 3: tuần có đổi giờ mùa hè, hai biên vẫn là 00:00 local."""
    start, end = week_bounds(date(2026, 3, 2))

    assert start == datetime(2026, 3, 2, 6, 0, tzinfo=UTC)
    assert end == datetime(2026, 3, 9, 5, 0, tzinfo=UTC)


def test_group_by_week_keeps_order_and_opens_two_recent_weeks() -> None:
    """Mục 2, 3: giữ thứ tự đầu vào, tuần này và tuần trước mở, còn lại thu gọn."""
    items = [
        Item(6, _noon(2026, 12, 29)),
        Item(5, _noon(2026, 12, 28)),
        Item(4, _noon(2026, 12, 27)),  # Chủ nhật tuần trước
        Item(3, _noon(2026, 12, 20)),
        Item(2, _noon(2025, 12, 15)),
        Item(1, None),
    ]

    groups = group_by_week(items, TODAY, lambda i: i.sent_at)

    assert _shape(groups) == [
        ("This week · 28/12 – 03/01", [6, 5], True),
        ("Last week · 21/12 – 27/12", [4], True),
        ("Week 14/12 – 20/12", [3], False),
        ("Week 15/12/2025 – 21/12/2025", [2], False),
        ("No date", [1], False),
    ]


@pytest.mark.parametrize("recent_day", [29, 22])
def test_group_by_week_with_one_recent_week_opens_only_it(recent_day: int) -> None:
    """Mục 2: có một trong hai tuần gần nhất thì chỉ nhóm đó mở."""
    items = [Item(2, _noon(2026, 12, recent_day)), Item(1, _noon(2026, 12, 1))]

    groups = group_by_week(items, TODAY, lambda i: i.sent_at)

    assert [g.open for g in groups] == [True, False]


def test_group_by_week_without_recent_weeks_opens_first() -> None:
    """Mục 2: không có nhóm nào trong hai tuần gần nhất thì mở nhóm đầu tiên."""
    items = [Item(3, _noon(2026, 12, 15)), Item(2, _noon(2026, 12, 8)), Item(1, None)]

    groups = group_by_week(items, TODAY, lambda i: i.sent_at)

    assert [g.open for g in groups] == [True, False, False]


def test_group_by_week_only_undated_is_open() -> None:
    """Mục 2: nhóm `No date` là nhóm đầu tiên thì mở."""
    groups = group_by_week([Item(1, None)], TODAY, lambda i: i.sent_at)

    assert _shape(groups) == [("No date", [1], True)]


def test_group_by_week_open_all() -> None:
    """Mục 2, 3: `open_all` mở mọi nhóm."""
    items = [Item(3, _noon(2026, 12, 29)), Item(2, _noon(2026, 12, 1)), Item(1, None)]

    groups = group_by_week(items, TODAY, lambda i: i.sent_at, open_all=True)

    assert [g.open for g in groups] == [True, True, True]


def test_group_by_week_empty() -> None:
    """Mục 3: không có phần tử thì không có nhóm."""
    assert group_by_week([], TODAY, lambda i: None) == []


def test_group_by_week_uses_local_date(vietnam_tz: None) -> None:
    """Mục 2: tuần tính theo giờ local, không theo UTC."""
    items = [
        Item(2, datetime(2026, 12, 27, 20, 0, tzinfo=UTC)),  # 28/12 giờ local
        Item(1, datetime(2026, 12, 27, 10, 0, tzinfo=UTC)),  # 27/12 giờ local
    ]

    groups = group_by_week(items, TODAY, lambda i: i.sent_at)

    assert [(g.label, [i.id for i in g.items]) for g in groups] == [
        ("This week · 28/12 – 03/01", [2]),
        ("Last week · 21/12 – 27/12", [1]),
    ]

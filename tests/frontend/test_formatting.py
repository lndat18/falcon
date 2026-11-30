from datetime import UTC, datetime

import pytest

from falcon.frontend.formatting import format_datetime, format_size


def test_format_datetime_uses_local_timezone() -> None:
    value = datetime(2026, 9, 11, 3, 5, tzinfo=UTC)
    assert format_datetime(value) == value.astimezone().strftime("%d/%m/%Y %H:%M")
    assert format_datetime(None) == "—"


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (0, "0 B"),
        (1023, "1023 B"),
        (1536, "1.5 KB"),
        (5 * 1024**2, "5.0 MB"),
        (3 * 1024**4, "3072.0 GB"),
    ],
)
def test_format_size(size: int, expected: str) -> None:
    assert format_size(size) == expected

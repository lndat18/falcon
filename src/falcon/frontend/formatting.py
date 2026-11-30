"""Định dạng giá trị hiển thị trên web (hàm thuần, dùng làm Jinja filter)."""

from datetime import datetime

_SIZE_UNITS = ("KB", "MB", "GB")


def format_datetime(value: datetime | None) -> str:
    """Ngày giờ theo múi giờ của máy chạy web, kiểu Việt Nam `dd/mm/yyyy HH:MM`.

    Args:
        value: Thời điểm có múi giờ, hoặc `None` nếu mail thiếu header Date.

    Returns:
        Chuỗi ngày giờ, hoặc `—`.

    """
    return value.astimezone().strftime("%d/%m/%Y %H:%M") if value else "—"


def format_size(size_bytes: int) -> str:
    """Dung lượng dễ đọc (B, KB, MB, GB; cơ số 1024).

    Args:
        size_bytes: Số byte, không âm.

    Returns:
        Chuỗi kèm đơn vị.

    """
    if size_bytes < 1024:
        return f"{size_bytes} B"
    size = float(size_bytes)
    for unit in _SIZE_UNITS:
        size /= 1024
        if size < 1024 or unit == _SIZE_UNITS[-1]:
            break
    return f"{size:.1f} {unit}"

"""Chọn folder IMAP cần đồng bộ từ cấu hình và danh sách folder server báo (hàm thuần)."""

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

ALL_FOLDERS = "*"
_EXCLUDED_FLAGS = frozenset({"\\trash", "\\junk"})


class FolderInfo(BaseModel):
    r"""Một folder trong kết quả IMAP `LIST`.

    Attributes:
        name: Tên nguyên văn (không strip: có folder tên `Onhand ` kết thúc bằng dấu cách).
        flags: Cờ của folder, chữ thường (vd. `\\junk`).

    """

    model_config = ConfigDict(frozen=True)

    name: str
    flags: frozenset[str]


def resolve_folders(
    configured: Sequence[str], available: Sequence[FolderInfo], exclude: Sequence[str]
) -> list[str]:
    r"""Quy cấu hình `SYNC_FOLDERS` thành danh sách folder cụ thể.

    `*` lấy mọi folder server báo (giữ thứ tự server), trừ tên nằm trong `exclude` hoặc có cờ
    `\\trash`/`\\junk`. Tên tường minh giữ thứ tự cấu hình và chỉ bị loại theo `exclude`; tên
    không có trên server vẫn được trả lại để sync báo `unavailable`.

    Args:
        configured: `("*",)` hoặc danh sách tên.
        available: Folder server báo.
        exclude: Tên folder bị loại, so khớp không phân biệt hoa/thường.

    Returns:
        Danh sách tên folder không trùng lặp.

    """
    excluded = {name.casefold() for name in exclude}
    names: list[str] = []
    for entry in configured:
        if entry == ALL_FOLDERS:
            names += [
                info.name
                for info in available
                if not info.flags & _EXCLUDED_FLAGS and info.name.casefold() not in excluded
            ]
        elif entry.casefold() not in excluded:
            names.append(entry)
    return list(dict.fromkeys(names))

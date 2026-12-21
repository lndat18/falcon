"""Đọc file tóm tắt email do agent ghi (`<DATA_DIR>/digests/<mã>.json`) để hiển thị theo kênh.

Chỉ đọc JSON thuần, không import `falcon.agent`: hai bên chung nhau hợp đồng file.
"""

import json
from pathlib import Path
from typing import Any

CHANNELS = ("shipper", "agency", "airline", "warehouse", "trucker", "internal")


def load_digests_by_channel(data_dir: Path, code: str) -> dict[str, list[dict[str, Any]]]:
    """Đọc bản tóm tắt của shipment, nhóm theo kênh, email mới nhất trước.

    Args:
        data_dir: Thư mục gốc `DATA_DIR`.
        code: Mã shipment.

    Returns:
        Từ điển kênh → danh sách bản ghi. Luôn có đủ mọi kênh; file thiếu hoặc hỏng thì mọi kênh
        rỗng (web vẫn chạy, chỉ chưa có tóm tắt).

    """
    grouped: dict[str, list[dict[str, Any]]] = {channel: [] for channel in CHANNELS}
    path = data_dir / "digests" / f"{code}.json"
    try:
        records = json.loads(path.read_text(encoding="utf-8"))["records"]
    except OSError, ValueError, KeyError, TypeError:
        return grouped
    for record in records:
        if record.get("channel") in grouped:
            grouped[record["channel"]].append(record)
    for items in grouped.values():
        items.sort(key=lambda r: (r.get("sent_at") or "", r["email_id"]), reverse=True)
    return grouped

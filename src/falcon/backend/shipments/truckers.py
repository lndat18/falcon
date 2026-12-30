"""Danh sách trucker được phép gợi ý (`quotes_spec.md` mục 4)."""

import os
import re
import tomllib
from collections.abc import Sequence
from pathlib import Path

DEFAULT_TRUCKERS_PATH = Path("config/truckers.toml")


def load_recommended_truckers(path: Path | None = None) -> list[str]:
    """Đọc từ tham số, rồi `TRUCKERS_FILE`, rồi `config/truckers.toml`. Không có file: rỗng."""
    path = path or Path(os.environ.get("TRUCKERS_FILE") or DEFAULT_TRUCKERS_PATH)
    if not path.exists():
        return []
    names = tomllib.loads(path.read_text(encoding="utf-8")).get("recommended", [])
    if not isinstance(names, list) or not all(isinstance(n, str) and n.strip() for n in names):
        raise ValueError("`recommended` phải là danh sách tên hãng")
    return [n.strip() for n in names]


def is_recommended(carrier: str, names: Sequence[str]) -> bool:
    """Tên trong danh sách xuất hiện thành cụm từ trọn vẹn trong tên hãng, không kể hoa thường."""
    return any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", carrier, re.IGNORECASE) for n in names)

"""Tiến trình của lần lấy giá gần nhất: chương trình lấy giá ghi, web đọc.

Lưu ở `DATA_DIR/quote_progress/<mã>/`: `progress.json`, ảnh `step-NNN.jpg` và `live.jpg`
(khung hình mới nhất của Chrome, để web chiếu trực tiếp).
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, TypeAdapter, ValidationError

Actor = Literal["code", "agent"]


class ProgressStep(BaseModel):
    """Một bước đã làm."""

    at: datetime
    site: str
    actor: Actor
    text: str
    shot: str | None = None  # tên file ảnh chụp lúc ghi bước


_STEPS = TypeAdapter(list[ProgressStep])


def _folder(data_dir: Path, shipment: str) -> Path:
    return data_dir / "quote_progress" / shipment.upper()


def reset_progress(data_dir: Path, shipment: str) -> None:
    """Bỏ tiến trình của lần trước."""
    folder = _folder(data_dir, shipment)
    for path in (*folder.glob("step-*.jpg"), folder / "progress.json", folder / "live.jpg"):
        path.unlink(missing_ok=True)


def read_progress(data_dir: Path, shipment: str) -> list[ProgressStep]:
    """Các bước theo thứ tự; chưa có hoặc file hỏng thì rỗng."""
    try:
        return _STEPS.validate_json((_folder(data_dir, shipment) / "progress.json").read_bytes())
    except OSError, ValidationError:
        return []


def add_step(
    data_dir: Path,
    shipment: str,
    site: str,
    actor: Actor,
    text: str,
    image: bytes | None = None,
) -> None:
    """Thêm một bước; ghi nguyên tử để web không đọc phải file dở."""
    folder = _folder(data_dir, shipment)
    folder.mkdir(parents=True, exist_ok=True)
    steps = read_progress(data_dir, shipment)
    shot = None
    if image is not None:
        shot = f"step-{len(steps) + 1:03d}.jpg"
        (folder / shot).write_bytes(image)
    step = ProgressStep(at=datetime.now(UTC), site=site, actor=actor, text=text, shot=shot)
    temporary = folder / "progress.json.tmp"
    temporary.write_bytes(_STEPS.dump_json([*steps, step]))
    temporary.replace(folder / "progress.json")


def progress_shot(data_dir: Path, shipment: str, name: str) -> Path | None:
    """Đường dẫn ảnh có trong tiến trình; tên lạ thì `None`."""
    for step in read_progress(data_dir, shipment):
        if step.shot == name:
            path = _folder(data_dir, shipment) / name
            return path if path.is_file() else None
    return None


def write_live(data_dir: Path, shipment: str, image: bytes) -> None:
    """Ghi khung hình mới nhất; ghi nguyên tử để web không đọc phải file dở."""
    folder = _folder(data_dir, shipment)
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / "live.jpg.tmp"
    temporary.write_bytes(image)
    temporary.replace(folder / "live.jpg")


def live_frame(data_dir: Path, shipment: str) -> bytes | None:
    """Khung hình mới nhất; chưa có thì `None`."""
    try:
        return (_folder(data_dir, shipment) / "live.jpg").read_bytes()
    except OSError:
        return None


def clear_live(data_dir: Path, shipment: str) -> None:
    """Bỏ khung hình đang chiếu."""
    (_folder(data_dir, shipment) / "live.jpg").unlink(missing_ok=True)

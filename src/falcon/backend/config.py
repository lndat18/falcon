"""Đọc cấu hình từ biến môi trường / file .env (không commit bí mật)."""

import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field

load_dotenv()
# Cấu hình đồng bộ không bí mật (SYNC_SINCE, SYNC_FOLDERS).
# `.env` và biến môi trường thắng file này.
# Trong Docker, docker-compose.yml nạp file này qua `env_file`
# nên đường dẫn dưới đây chỉ dùng khi chạy tay.
load_dotenv(Path(__file__).resolve().parents[3] / "config" / "sync.toml")


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Thiếu biến môi trường {name} (xem .env)")
    return value


DEFAULT_EXCLUDE_FOLDERS = ("Spam", "Trash", "Drafts")


def _split_names(raw: str) -> tuple[str, ...]:
    return tuple(name.strip() for name in raw.split(",") if name.strip())


@dataclass(frozen=True)
class ImapConfig:
    """Thông tin đăng nhập IMAP."""

    host: str
    port: int
    user: str
    password: str = field(repr=False)  # repr=False: không lộ mật khẩu khi log

    @classmethod
    def from_env(cls) -> ImapConfig:
        """Đọc `IMAP_HOST/PORT/USER/PASSWORD` từ môi trường."""
        return cls(
            host=_require("IMAP_HOST"),
            port=int(os.environ.get("IMAP_PORT") or "993"),
            user=_require("IMAP_USER"),
            password=_require("IMAP_PASSWORD"),
        )


class DatabaseConfig(BaseModel):
    """Cấu hình kết nối PostgreSQL."""

    model_config = ConfigDict(frozen=True)

    database_url: str = Field(repr=False)  # có thể chứa mật khẩu

    @classmethod
    def from_env(cls) -> DatabaseConfig:
        """Đọc `DATABASE_URL` (bắt buộc)."""
        return cls(database_url=_require("DATABASE_URL"))


class SyncConfig(BaseModel):
    """Cấu hình worker đồng bộ email."""

    model_config = ConfigDict(frozen=True)

    data_dir: Path
    folders: tuple[str, ...]
    exclude_folders: tuple[str, ...] = DEFAULT_EXCLUDE_FOLDERS
    interval_seconds: int = Field(gt=0)
    since: date | None = None

    @classmethod
    def from_env(cls) -> SyncConfig:
        """Đọc các biến `DATA_DIR`, `SYNC_*` từ môi trường.

        `SYNC_FOLDERS` mặc định `*` (mọi folder trừ `SYNC_EXCLUDE_FOLDERS`).
        """
        folders = _split_names(os.environ.get("SYNC_FOLDERS") or "*")
        exclude = os.environ.get("SYNC_EXCLUDE_FOLDERS")
        exclude_folders = _split_names(exclude) if exclude else DEFAULT_EXCLUDE_FOLDERS
        data_dir = os.environ.get("DATA_DIR") or "~/falcon_data"
        return cls(
            data_dir=Path(data_dir).expanduser(),
            folders=folders,
            exclude_folders=exclude_folders,
            interval_seconds=int(os.environ.get("SYNC_INTERVAL_SECONDS") or "300"),
            since=os.environ.get("SYNC_SINCE") or None,
        )

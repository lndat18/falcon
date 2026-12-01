"""CLI Typer: `falcon db migrate | mail folders|peek | sync | web`."""

import imaplib
import logging
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import cast

import psycopg
import typer
import uvicorn
from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

from falcon.backend.config import DatabaseConfig, ImapConfig, SyncConfig
from falcon.backend.ingestion.imap_client import ImapClient
from falcon.backend.ingestion.parser import parse_email
from falcon.backend.ingestion.repository import IngestionRepository
from falcon.backend.ingestion.sync import FolderSyncResult, run_sync
from falcon.backend.storage.connection import make_dict_connection
from falcon.backend.storage.migrate import apply_migrations, pending_migrations
from falcon.frontend.app import create_app

logger = logging.getLogger("falcon")

app = typer.Typer(help="Falcon: gom email theo shipment và xem trên web.", no_args_is_help=True)
db_app = typer.Typer(help="Lệnh cơ sở dữ liệu.", no_args_is_help=True)
mail_app = typer.Typer(help="Kiểm tra hộp thư (chỉ đọc).", no_args_is_help=True)
app.add_typer(db_app, name="db")
app.add_typer(mail_app, name="mail")


@app.callback()
def _configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


@contextmanager
def _friendly_errors() -> Iterator[None]:
    """Đổi lỗi cấu hình/IMAP/DB thành một dòng thông báo và thoát mã 1."""
    try:
        yield
    except typer.Exit, typer.Abort:
        raise  # hai loại này kế thừa RuntimeError, không được coi là lỗi cấu hình
    except psycopg.Error as exc:
        # Không in thông điệp: nó có thể chứa DATABASE_URL kèm mật khẩu.
        _fail(f"Lỗi PostgreSQL ({type(exc).__name__}). Kiểm tra server và DATABASE_URL.")
    except imaplib.IMAP4.error as exc:
        _fail(f"Lỗi IMAP: {exc}")
    except OSError as exc:
        _fail(f"Lỗi mạng hoặc ổ đĩa: {type(exc).__name__}")
    except (RuntimeError, ValueError) as exc:
        _fail(f"Lỗi cấu hình: {exc}")


def _fail(message: str) -> None:
    typer.echo(message, err=True)
    raise typer.Exit(1)


@db_app.command("migrate")
def db_migrate() -> None:
    """Tạo/cập nhật schema PostgreSQL (chạy lại an toàn)."""
    with _friendly_errors():
        with make_dict_connection(DatabaseConfig.from_env().database_url) as conn:
            applied = apply_migrations(conn)
        typer.echo(f"Đã áp dụng migration: {applied}" if applied else "Schema đã cập nhật.")


@mail_app.command("folders")
def mail_folders() -> None:
    """Liệt kê tên folder thật trên server để điền `SYNC_FOLDERS`."""
    with _friendly_errors(), ImapClient(ImapConfig.from_env()) as client:
        for name in client.list_folders():
            typer.echo(name)


@mail_app.command("peek")
def mail_peek(
    folder: str = typer.Option("INBOX", help="Folder cần xem."),
    limit: int = typer.Option(5, min=1, max=50, help="Số thư mới nhất."),
) -> None:
    """In ngày, người gửi, tiêu đề, nội dung của vài thư mới nhất (không lưu DB)."""
    with _friendly_errors(), ImapClient(ImapConfig.from_env()) as client:
        for uid in client.search(folder, "ALL")[-limit:]:
            mail = parse_email(client.fetch(uid))
            typer.echo("-" * 70)
            typer.echo(f"Ngày   : {mail.sent_at}")
            typer.echo(f"Từ     : {mail.from_addr}")
            typer.echo(f"Tiêu đề: {mail.subject}")
            typer.echo(f"Nội dung:\n{mail.body_text}")


def _sync_once(
    database: DatabaseConfig, imap: ImapConfig, config: SyncConfig, full: bool = False
) -> bool:
    """Chạy một lượt sync, ghi kết quả vào `sync_status`; trả True nếu thành công hoàn toàn."""
    with make_dict_connection(database.database_url) as conn:
        repository = IngestionRepository(conn)
        try:
            results = run_sync(
                repository,
                lambda: ImapClient(imap, since=config.since),
                config.folders,
                config.data_dir,
                full,
            )
        except Exception as exc:
            # Chỉ ghi kiểu lỗi: thông điệp có thể chứa mật khẩu hoặc nội dung mail.
            with suppress(psycopg.Error):
                repository.record_sync_result(type(exc).__name__)
            raise
        if results is None:
            return True
        repository.record_sync_result(_failures(results))
    _report(results)
    return all(result.ok for result in results)


def _failures(results: list[FolderSyncResult]) -> str:
    """Tóm tắt folder lỗi (tiếng Anh, hiện trên web); rỗng nếu mọi folder OK."""
    return "; ".join(
        f"{r.folder}: cannot open" if r.unavailable else f"{r.folder}: failed at UID {r.failed_uid}"
        for r in results
        if not r.ok
    )


def _report(results: list[FolderSyncResult]) -> None:
    for r in results:
        if r.unavailable:
            typer.echo(f"{r.folder}: KHÔNG MỞ ĐƯỢC (xem `falcon mail folders`)")
            continue
        status = "OK" if r.ok else f"LỖI tại UID {r.failed_uid}"
        typer.echo(
            f"{r.folder}: {status} | mới {r.stored}, đã có {r.already_present}, "
            f"bỏ qua {r.skipped_no_code}"
        )


@app.command("sync")
def sync(
    loop: bool = typer.Option(False, "--loop", help="Lặp theo SYNC_INTERVAL_SECONDS."),
    full: bool = typer.Option(
        False, "--full", help="Quét lại từ đầu (sau khi lùi SYNC_SINCE hoặc đổi quy tắc)."
    ),
) -> None:
    """Kéo mail có mã shipment trong subject vào PostgreSQL."""
    with _friendly_errors():
        database = DatabaseConfig.from_env()
        imap, config = ImapConfig.from_env(), SyncConfig.from_env()
        logger.info("Folder: %s | từ ngày: %s", ", ".join(config.folders), config.since or "tất cả")
        if not loop:
            raise typer.Exit(0 if _sync_once(database, imap, config, full) else 1)
    while True:
        try:
            _sync_once(database, imap, config, full)
            full = False  # chỉ quét lại toàn bộ ở lượt đầu thành công
        except Exception as exc:  # noqa: BLE001 - loop phải sống qua lỗi tạm thời
            logger.error("Lượt sync thất bại: %s", type(exc).__name__)
        time.sleep(config.interval_seconds)


@app.command("web")
def web(
    port: int = typer.Option(8000, help="Cổng lắng nghe."),
    host: str = typer.Option(
        "127.0.0.1",
        help="Địa chỉ lắng nghe. Chỉ dùng 0.0.0.0 trong Docker, nơi compose giới hạn cổng "
        "về 127.0.0.1 của máy: web chưa có đăng nhập.",
    ),
) -> None:
    """Chạy web UI xem shipment và email."""
    with _friendly_errors():
        database, config = DatabaseConfig.from_env(), SyncConfig.from_env()
        with make_dict_connection(database.database_url) as conn:
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
    raw_pool = ConnectionPool(
        database.database_url,
        kwargs={"autocommit": True, "row_factory": dict_row},
        open=True,
    )
    pool = cast("ConnectionPool[Connection[DictRow]]", raw_pool)
    with raw_pool:
        web_app = create_app(pool, config.data_dir, config.interval_seconds)
        uvicorn.run(web_app, host=host, port=port)


if __name__ == "__main__":
    sys.exit(app())

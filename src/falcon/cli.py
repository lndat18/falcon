"""CLI Typer: `falcon db migrate | mail ... | sync | threads CODE | digests | parties | web`."""

import imaplib
import json
import logging
import sys
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, cast

import psycopg
import typer
import uvicorn
from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

from falcon.agent.extraction.digest_store import digest_path, relabel_digests
from falcon.agent.extraction.thread_builder import build_extraction_input
from falcon.backend import (
    DatabaseConfig,
    ImapConfig,
    ShipmentRepository,
    SyncConfig,
    make_dict_connection,
)
from falcon.backend.ingestion.backfill import backfill_thread_headers
from falcon.backend.ingestion.folders import ALL_FOLDERS, FolderInfo, resolve_folders
from falcon.backend.ingestion.imap_client import ImapClient
from falcon.backend.ingestion.parser import parse_email
from falcon.backend.ingestion.repository import IngestionRepository
from falcon.backend.ingestion.sync import FolderSyncResult, run_sync
from falcon.backend.shipments.evaluation import EvalRow, evaluate, format_report, prediction_key
from falcon.backend.shipments.gold import GoldRepository, GoldShipment
from falcon.backend.shipments.parties import group_email, load_party_directory
from falcon.backend.shipments.threads import format_thread_report, group_threads
from falcon.backend.storage.migrate import apply_migrations, pending_migrations
from falcon.frontend.app import create_app

logger = logging.getLogger("falcon")

app = typer.Typer(help="Falcon: gom email theo shipment và xem trên web.", no_args_is_help=True)
db_app = typer.Typer(help="Lệnh cơ sở dữ liệu.", no_args_is_help=True)
mail_app = typer.Typer(help="Kiểm tra hộp thư (chỉ đọc).", no_args_is_help=True)
app.add_typer(db_app, name="db")
digests_app = typer.Typer(help="Lệnh file tóm tắt email.", no_args_is_help=True)
app.add_typer(mail_app, name="mail")
app.add_typer(digests_app, name="digests")
parties_app = typer.Typer(
    help="Nhóm của các bên: đo phân nhóm với nhãn chuẩn.", no_args_is_help=True
)
app.add_typer(parties_app, name="parties")
_EPOCH = datetime.min.replace(tzinfo=UTC)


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


@mail_app.command("backfill-thread-headers")
def mail_backfill_thread_headers(
    batch_size: int = typer.Option(200, min=1, max=1000, help="Số UID mỗi lần fetch."),
) -> None:
    """Điền In-Reply-To/References cho email đã sync (chỉ tải header, không đổi cờ đã đọc)."""
    with _friendly_errors():
        database = DatabaseConfig.from_env()
        with (
            make_dict_connection(database.database_url) as conn,
            ImapClient(ImapConfig.from_env()) as client,
        ):
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
            result = backfill_thread_headers(IngestionRepository(conn), client, batch_size)
        typer.echo(
            f"updated={result.updated} missing_on_server={result.missing_on_server} "
            f"stale_uidvalidity={result.stale_uidvalidity} "
            f"failed_folders={','.join(result.failed_folders) or '-'}"
        )
        if result.failed_folders:
            raise typer.Exit(1)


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
                _resolve_sync_folders(imap, config),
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


def _resolve_sync_folders(imap: ImapConfig, config: SyncConfig) -> list[str]:
    """Quy `SYNC_FOLDERS` (có thể là `*`) thành tên folder cụ thể; chỉ kết nối khi cần `*`."""
    available: list[FolderInfo] = []
    if ALL_FOLDERS in config.folders:
        with ImapClient(imap) as client:
            available = client.list_folder_infos()
    return resolve_folders(config.folders, available, config.exclude_folders)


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
            f"{r.folder}: {status} | mới {r.stored} (chưa có mã {r.stored_unassigned}), "
            f"đã có {r.already_present}"
        )


@app.command("sync")
def sync(
    loop: bool = typer.Option(False, "--loop", help="Lặp theo SYNC_INTERVAL_SECONDS."),
    full: bool = typer.Option(
        False, "--full", help="Quét lại từ đầu (sau khi lùi SYNC_SINCE hoặc đổi quy tắc)."
    ),
) -> None:
    """Kéo mọi mail (kể cả chưa có mã shipment) vào PostgreSQL, trừ các folder bị loại."""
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


@app.command("threads")
def threads(code: str = typer.Argument(..., help="Mã shipment, ví dụ AE-49270.")) -> None:
    """Xem các chuỗi reply của một shipment, mỗi email kèm nhóm của nó (chỉ đọc DB)."""
    with _friendly_errors():
        with make_dict_connection(DatabaseConfig.from_env().database_url) as conn:
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
            detail = ShipmentRepository(conn).get_shipment_detail(code)
        if detail is None:
            _fail(f"Không có shipment {code.upper()}.")
        else:
            report = format_thread_report(
                detail.code, group_threads(detail.emails), load_party_directory()
            )
            typer.echo(report)


@digests_app.command("relabel")
def digests_relabel(
    code: str | None = typer.Argument(
        None, help="Mã shipment; bỏ trống để làm mọi file trong DATA_DIR/digests."
    ),
) -> None:
    """Gán lại nhóm cho file tóm tắt đã có theo từng email, không gọi LLM."""
    with _friendly_errors():
        data_dir = SyncConfig.from_env().data_dir
        if code:
            codes = [code.upper()]
        else:
            codes = sorted(p.stem for p in (data_dir / "digests").glob("*.json"))
        if not codes:
            typer.echo("Không có file tóm tắt nào.")
            return
        with make_dict_connection(DatabaseConfig.from_env().database_url) as conn:
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
            repository = ShipmentRepository(conn)
            for item in codes:
                _relabel_one(repository, data_dir, item)


def _relabel_one(repository: ShipmentRepository, data_dir: Path, code: str) -> None:
    """Gán lại kênh cho một shipment và in tóm tắt."""
    if not digest_path(data_dir, code).is_file():
        typer.echo(f"{code}: chưa có file tóm tắt, bỏ qua.")
        return
    detail = repository.get_shipment_detail(code)
    if detail is None:
        typer.echo(f"{code}: không có shipment trong DB, bỏ qua.")
        return
    emails = build_extraction_input(detail).emails
    changed = relabel_digests(data_dir, code, emails)
    stored = {e.id for e in emails}
    counts = Counter(
        r.get("channel", "unknown")
        for r in _read_records(digest_path(data_dir, code))
        if r.get("email_id") in stored
    )
    summary = ", ".join(f"{name}={n}" for name, n in sorted(counts.items())) or "-"
    typer.echo(f"{code}: {sum(counts.values())} record, đổi kênh {changed} | {summary}")


def _read_records(path: Path) -> list[dict[str, object]]:
    """Đọc danh sách record thô của file tóm tắt; rỗng nếu file hỏng."""
    try:
        records = json.loads(path.read_text(encoding="utf-8"))["records"]
    except json.JSONDecodeError, KeyError, TypeError:
        return []
    return cast("list[dict[str, object]]", records)


class EvalSplit(StrEnum):
    """Tập shipment đưa vào đo."""

    ALL = "all"
    DEV = "dev"
    HOLDOUT = "holdout"


@parties_app.command("eval")
def parties_eval(
    code: str | None = typer.Argument(None, help="Mã shipment; bỏ trống để đo cả bộ nhãn."),
    split: Annotated[
        EvalSplit, typer.Option("--split", help="all | dev | holdout; bỏ qua khi có CODE.")
    ] = EvalSplit.ALL,
) -> None:
    """So nhóm code gán (bảng tra hiện tại) với nhãn chuẩn; không in subject hay thân thư."""
    with _friendly_errors():
        with make_dict_connection(DatabaseConfig.from_env().database_url) as conn:
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
            gold, shipments = GoldRepository(conn), ShipmentRepository(conn)
            listed = gold.list_gold_shipments()
            if code:
                code = code.upper()
                if shipments.get_shipment_detail(code) is None:
                    _fail(f"Không có shipment {code}.")
                known = {s.code: s for s in listed}
                selected = [
                    known.get(code) or GoldShipment(code=code, holdout=False, labeled=0, total=0)
                ]
            else:
                selected = [
                    s
                    for s in listed
                    if split is EvalSplit.ALL or s.holdout == (split is EvalSplit.HOLDOUT)
                ]
            rows = _eval_rows(gold, shipments, [s.code for s in selected])
        if not rows:
            typer.echo("Chưa có email nào có nhãn.")
            raise typer.Exit(1)
        counted = {row.code for row in rows}
        holdout = sum(1 for s in selected if s.holdout and s.code in counted)
        header = (
            f"Bộ nhãn: {len(counted)} shipment (dev {len(counted) - holdout}, giữ riêng {holdout}),"
            f" {len(rows)} email có nhãn"
        )
        typer.echo(format_report(evaluate(rows), header))


def _eval_rows(
    gold: GoldRepository, shipments: ShipmentRepository, codes: list[str]
) -> list[EvalRow]:
    """Mỗi email có nhãn một dòng; email chung nhiều shipment chỉ tính ở shipment mã nhỏ nhất."""
    directory = load_party_directory()
    rows: list[EvalRow] = []
    seen: set[int] = set()
    for code in sorted(codes):
        detail = shipments.get_shipment_detail(code)
        labels = gold.get_labels(code)
        if detail is None or not labels:
            continue
        ordered = sorted(detail.emails, key=lambda e: (e.sent_at or _EPOCH, e.id))
        for number, email in enumerate(ordered, start=1):
            if email.id not in labels or email.id in seen:
                continue
            seen.add(email.id)
            rows.append(
                EvalRow(
                    code=detail.code,
                    number=number,
                    email_id=email.id,
                    predicted=prediction_key(group_email(email, directory)),
                    gold=labels[email.id],
                )
            )
    return rows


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

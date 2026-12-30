"""CLI Typer: `falcon db | mail | sync | threads | digests | parties | classify | rubric | web`."""

import asyncio
import imaplib
import json
import logging
import os
import sys
import time
from collections import Counter
from collections.abc import Iterator, Mapping
from contextlib import contextmanager, suppress
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Annotated, NamedTuple, NoReturn, cast

import psycopg
import typer
import uvicorn
from playwright.sync_api import sync_playwright
from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool
from pydantic import TypeAdapter

from falcon.agent.classification.ai_groups import Job, format_ai_report, pending_jobs, run_jobs
from falcon.agent.classification.distill import (
    DEFAULT_DISTILL_MODEL,
    DevError,
    DomainProposal,
    build_dev_set,
    dev_ref,
    distill_rubric,
    distill_with_claude,
)
from falcon.agent.classification.email_classifier import (
    PROMPT_VERSION,
    ClassifyFn,
    classify_email,
    classify_with_claude,
    make_claude_classify_fn,
)
from falcon.agent.classification.email_input import EmailBlock, build_email_blocks, render_prompt
from falcon.agent.classification.llm_eval import EvalItem, format_llm_report, format_rule_report
from falcon.agent.classification.lookback import MAX_LOOKBACK, lookback_chain
from falcon.agent.classification.rubric import (
    Rubric,
    RubricError,
    forbidden_terms,
    load_rubric,
    next_version,
    save_rubric,
    validate_rubric,
)
from falcon.agent.cleaning.signature_llm import (
    ResolveSummary,
    extract_with_claude,
    pending_blocks,
    resolve_signatures,
)
from falcon.agent.extraction.digest_store import digest_path, relabel_digests
from falcon.agent.extraction.pickup import (
    DEFAULT_MODEL as PICKUP_MODEL,
)
from falcon.agent.extraction.pickup import (
    PROMPT_VERSION as PICKUP_PROMPT_VERSION,
)
from falcon.agent.extraction.pickup import (
    PickupInput,
    build_pickup_input,
    extract_pickup,
    format_pickup,
    guide_version,
)
from falcon.agent.extraction.thread_builder import build_extraction_input
from falcon.agent.quoting.fallback import FALLBACK_MODEL
from falcon.agent.quoting.runner import Browser, run_request
from falcon.agent.tracing import for_shipment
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
from falcon.backend.shipments.ai_groups import AiGroupRepository
from falcon.backend.shipments.destination import Destination, shipment_destination
from falcon.backend.shipments.evaluation import EvalRow, evaluate, format_report, prediction_key
from falcon.backend.shipments.gold import GoldRepository, GoldShipment
from falcon.backend.shipments.models import EmailView, ShipmentDetail, SignatureFields
from falcon.backend.shipments.parties import (
    Channel,
    PartyDirectory,
    group_email,
    load_party_directory,
)
from falcon.backend.shipments.parties_edit import (
    AlreadyKnownError,
    InvalidEntryError,
    PartyEntry,
    add_party_entry,
    entry_for,
)
from falcon.backend.shipments.pickup import PickupInfo, PickupRepository
from falcon.backend.shipments.quote_requests import QuoteRequestRepository
from falcon.backend.shipments.quotes import QuoteRepository, SiteQuotes
from falcon.backend.shipments.signatures import SignatureRepository
from falcon.backend.shipments.threads import format_thread_report, group_threads
from falcon.backend.shipments.warehouses import WarehouseRepository, load_warehouses
from falcon.backend.storage.attachments import attachment_path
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
classify_app = typer.Typer(
    help="Nhóm AI cho email code bỏ trống, hiện trên web.", no_args_is_help=True
)
app.add_typer(classify_app, name="classify")
clean_app = typer.Typer(help="Làm sạch email.", no_args_is_help=True)
app.add_typer(clean_app, name="clean")
rubric_app = typer.Typer(
    help="Rubric phân loại: Opus đúc kết từ nhãn dev, Haiku áp dụng.", no_args_is_help=True
)
app.add_typer(rubric_app, name="rubric")
pickup_app = typer.Typer(help="Thông tin để book trucker.", no_args_is_help=True)
app.add_typer(pickup_app, name="pickup")
warehouses_app = typer.Typer(help="Kho gần sân bay đi.", no_args_is_help=True)
app.add_typer(warehouses_app, name="warehouses")
quotes_app = typer.Typer(help="Giá trucker của lô hàng.", no_args_is_help=True)
app.add_typer(quotes_app, name="quotes")
_EPOCH = datetime.min.replace(tzinfo=UTC)
_SIGNATURE_MODEL = "haiku"
_LLM_PARALLEL = 4
_CLASSIFY_INTERVAL_SECONDS = 300
_PICKUP_POLL_SECONDS = 5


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


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)


@warehouses_app.command("import")
def warehouses_import() -> None:
    """Thay bảng kho bằng nội dung `config/warehouses.toml`."""
    with _friendly_errors():
        try:
            warehouses = load_warehouses()
        except (FileNotFoundError, ValueError) as exc:
            _fail(f"Không đọc được file kho: {exc}")
        with make_dict_connection(DatabaseConfig.from_env().database_url) as conn:
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
            WarehouseRepository(conn).replace_all(warehouses)
        typer.echo(f"Đã nạp {len(warehouses)} kho.")


@warehouses_app.command("list")
def warehouses_list() -> None:
    """In bảng kho."""
    with _friendly_errors():
        with make_dict_connection(DatabaseConfig.from_env().database_url) as conn:
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
            warehouses = WarehouseRepository(conn).list_all()
        for w in warehouses:
            typer.echo(f"{w.airport}  {w.name}")
            typer.echo(f"     {w.street}, {w.city}, {w.state} {w.zip_code}  {w.phone}".rstrip())
            typer.echo(f"     {', '.join(w.emails) or '(chưa có email)'}")
            typer.echo(f"     ONHAND: {w.onhand_subject or '(chưa biết)'}")


@quotes_app.command("import")
def quotes_import(
    file: str = typer.Argument(..., help="File JSON danh sách giá; `-` để đọc stdin."),
) -> None:
    """Nạp giá đã hỏi vào database (quotes_spec.md)."""
    with _friendly_errors():
        try:
            raw = sys.stdin.read() if file == "-" else Path(file).read_text(encoding="utf-8")
            quotes = TypeAdapter(list[SiteQuotes]).validate_json(raw)
        except (FileNotFoundError, ValueError) as exc:
            _fail(f"Không đọc được file giá: {type(exc).__name__}")
        with make_dict_connection(DatabaseConfig.from_env().database_url) as conn:
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
            repository = QuoteRepository(conn)
            try:
                with conn.transaction():
                    for site in quotes:
                        repository.save(site)
            except LookupError as exc:
                _fail(str(exc))
        typer.echo(f"Đã nạp giá của {len(quotes)} web.")


@quotes_app.command("run")
def quotes_run(
    loop: Annotated[bool, typer.Option("--loop", help="Chờ yêu cầu mới, hỏi mỗi 5 giây.")] = False,
    minimize: Annotated[bool, typer.Option("--minimize", help="Thu nhỏ cửa sổ Chrome.")] = False,
    model: Annotated[str, typer.Option("--model", help="Model dự phòng.")] = FALLBACK_MODEL,
) -> None:
    """Lấy giá trên web cho các yêu cầu bấm từ app (quoting_spec.md). Chạy ngoài Docker.

    Tự đăng nhập bằng tài khoản trong .env; không book. Chỉ log mã shipment, web và loại lỗi.
    """
    with _friendly_errors():
        database = DatabaseConfig.from_env()
        data_dir = SyncConfig.from_env().data_dir
        with make_dict_connection(database.database_url) as conn:
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
        with sync_playwright() as playwright:
            # Profile giữ cookie đăng nhập: nằm trong var/ (ngoài git).
            browser = Browser(
                lambda: playwright.chromium.launch_persistent_context(
                    "var/browser",
                    channel="chrome",
                    headless=False,  # có web chặn trình duyệt chạy ngầm
                    viewport={"width": 1440, "height": 900},
                )
            )
            try:
                while True:
                    _process_quote_requests(
                        browser, database.database_url, data_dir, model, minimize=minimize
                    )
                    if not loop:
                        return
                    time.sleep(_PICKUP_POLL_SECONDS)
            finally:
                browser.close()


def _process_quote_requests(
    browser: Browser, database_url: str, data_dir: Path, model: str, *, minimize: bool
) -> None:
    """Làm lần lượt cho đến khi hết yêu cầu đang chờ."""
    while True:
        with make_dict_connection(database_url) as conn:
            request = QuoteRequestRepository(conn).claim_next()
        if request is None:
            return
        try:
            error = run_request(
                browser.get(), request, database_url, data_dir, model, minimize=minimize
            )
        except Exception as exc:  # noqa: BLE001 - không chép thông điệp: có thể chứa bí mật
            error = f"Không lấy được giá: {type(exc).__name__}"
        with make_dict_connection(database_url) as conn:
            QuoteRequestRepository(conn).finish(request.shipment, error)
        logger.info("Báo giá %s: %s", request.shipment, "lỗi" if error else "xong")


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
            selected = _select_gold_shipments(gold, shipments, code, split)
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


def _select_gold_shipments(
    gold: GoldRepository, shipments: ShipmentRepository, code: str | None, split: EvalSplit
) -> list[GoldShipment]:
    """Shipment đưa vào đo: một mã, hoặc cả bộ nhãn theo `split`."""
    listed = gold.list_gold_shipments()
    if code:
        code = code.upper()
        if shipments.get_shipment_detail(code) is None:
            _fail(f"Không có shipment {code}.")
        known = {s.code: s for s in listed}
        return [known.get(code) or GoldShipment(code=code, holdout=False, labeled=0, total=0)]
    return [
        s for s in listed if split is EvalSplit.ALL or s.holdout == (split is EvalSplit.HOLDOUT)
    ]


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


@parties_app.command("input")
def parties_input(
    code: str = typer.Argument(..., help="Mã shipment."),
    email: Annotated[
        int | None,
        typer.Option("--email", min=1, help="Số thứ tự #N của email; mặc định mọi email."),
    ] = None,
    lookback: Annotated[
        int, typer.Option("--lookback", min=0, max=MAX_LOOKBACK, help="Số email lùi kèm theo.")
    ] = 0,
) -> None:
    """In input LLM sẽ nhận cho từng email (không gọi model, không cần khóa Claude).

    Mặc định in các email code gán `unknown` hoặc `conflict`. Lệnh in thân thư ra terminal: chỉ
    chạy ở máy của bạn, đừng dán kết quả lên nơi công khai.
    """
    with _friendly_errors():
        with make_dict_connection(DatabaseConfig.from_env().database_url) as conn:
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
            detail = ShipmentRepository(conn).get_shipment_detail(code.upper())
            signatures = _stored_signatures(conn)
        if detail is None:
            _fail(f"Không có shipment {code.upper()}.")
            return
        directory = load_party_directory()
        ordered = sorted(detail.emails, key=lambda e: (e.sent_at or _EPOCH, e.id))
        if email is not None and email > len(ordered):
            _fail(f"Shipment {detail.code} chỉ có {len(ordered)} email, không có #{email}.")
        blocks = build_email_blocks(detail.emails, directory, signatures=signatures)
        if email is not None:
            chosen = [ordered[email - 1]]
        else:
            chosen = [e for e in ordered if group_email(e, directory).group is None]
        if not chosen:
            typer.echo("Không có email unknown/conflict.")
            return
        for item in chosen:
            previous = [blocks[e.id] for e in lookback_chain(item, detail.emails, lookback)]
            typer.echo(render_prompt(blocks[item.id], previous))
            typer.echo("=" * 70)


@parties_app.command("llm-eval")
def parties_llm_eval(
    code: str | None = typer.Argument(None, help="Mã shipment; bỏ trống để đo cả bộ nhãn."),
    split: Annotated[
        EvalSplit, typer.Option("--split", help="all | dev | holdout; bỏ qua khi có CODE.")
    ] = EvalSplit.ALL,
    model: Annotated[str, typer.Option("--model", help="Model gọi qua Claude.")] = "opus",
    limit: Annotated[
        int, typer.Option("--limit", min=0, help="Số email tối đa; 0 = không giới hạn.")
    ] = 50,
    rubric_version: Annotated[
        str | None,
        typer.Option(
            "--rubric", help="Version rubric (vNNN) trong DATA_DIR/rubrics/classification."
        ),
    ] = None,
) -> None:
    """Chạy LLM phân loại trên email đã có nhãn, so với nhãn và với code.

    Gửi nội dung email cho Claude (được phép theo CLAUDE.md) và tốn chi phí: mỗi email gọi model
    tối đa 4 lần. Mặc định giới hạn 50 email. Báo cáo không in subject hay thân thư; kết quả từng
    email ghi vào `<DATA_DIR>/llm_eval/`.
    """
    with _friendly_errors():
        data_dir = SyncConfig.from_env().data_dir
        rubric = _load_rubric_or_fail(data_dir, rubric_version) if rubric_version else None
        with make_dict_connection(DatabaseConfig.from_env().database_url) as conn:
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
            gold, shipments = GoldRepository(conn), ShipmentRepository(conn)
            selected = _select_gold_shipments(gold, shipments, code, split)
            codes = [s.code for s in selected]
            jobs = _llm_eval_jobs(gold, shipments, codes, limit, _stored_signatures(conn))
        if not jobs:
            typer.echo("Chưa có email nào có nhãn.")
            raise typer.Exit(1)
        items = asyncio.run(_run_llm_eval(jobs, model, rubric))
        rubric_note = f", rubric {rubric.meta.version}" if rubric else ""
        header = (
            f"LLM {model}, prompt {PROMPT_VERSION}{rubric_note}: {len(items)} email có nhãn"
            f" ({len({i.code for i in items})} shipment)"
        )
        typer.echo(format_llm_report(items, header))
        if rubric:
            typer.echo("\n" + format_rule_report(items, rubric.rule_ids))
        # Có CODE thì split theo chính shipment đó, để file vẫn dùng được cho vòng sửa rubric.
        file_split = split if not code else _split_of(selected)
        out = _write_llm_eval(items, data_dir, model, file_split, rubric)
        typer.echo(f"\nKết quả từng email: {out}")


def _split_of(selected: list[GoldShipment]) -> EvalSplit:
    return EvalSplit.HOLDOUT if any(s.holdout for s in selected) else EvalSplit.DEV


def _rubrics_dir(data_dir: Path) -> Path:
    return data_dir / "rubrics" / "classification"


def _load_rubric_or_fail(data_dir: Path, version: str) -> Rubric:
    """Nạp rubric; thiếu file hoặc sai định dạng thì báo và thoát mã 1."""
    folder = _rubrics_dir(data_dir)
    try:
        return load_rubric(folder, version)
    except FileNotFoundError:
        _fail(f"Không có rubric {version}: {folder / f'{version}.md'}")
    except RubricError as exc:
        _fail(f"Rubric {version} không đạt kiểm tra: {exc}")


class _LlmJob(NamedTuple):
    """Một email cần chạy: ngữ cảnh của cả shipment để dựng input và lùi."""

    code: str
    number: int
    email_id: int
    gold: Channel
    code_prediction: str
    emails: list[EmailView]
    blocks: dict[int, EmailBlock]


def _llm_eval_jobs(
    gold: GoldRepository,
    shipments: ShipmentRepository,
    codes: list[str],
    limit: int,
    signatures: Mapping[str, SignatureFields],
) -> list[_LlmJob]:
    """Mỗi email có nhãn một việc; email chung nhiều shipment chỉ tính ở mã nhỏ nhất."""
    directory = load_party_directory()
    jobs: list[_LlmJob] = []
    seen: set[int] = set()
    for code in sorted(codes):
        detail = shipments.get_shipment_detail(code)
        labels = gold.get_labels(code)
        if detail is None or not labels:
            continue
        blocks = build_email_blocks(detail.emails, directory, signatures=signatures)
        ordered = sorted(detail.emails, key=lambda e: (e.sent_at or _EPOCH, e.id))
        for number, item in enumerate(ordered, start=1):
            if item.id not in labels or item.id in seen:
                continue
            if limit and len(jobs) >= limit:
                return jobs
            seen.add(item.id)
            jobs.append(
                _LlmJob(
                    detail.code,
                    number,
                    item.id,
                    labels[item.id],
                    prediction_key(group_email(item, directory)),
                    detail.emails,
                    blocks,
                )
            )
    return jobs


async def _run_llm_eval(
    jobs: list[_LlmJob], model: str, rubric: Rubric | None = None
) -> list[EvalItem]:
    directory = load_party_directory()
    slots = asyncio.Semaphore(_LLM_PARALLEL)
    classify_fn: ClassifyFn = (
        make_claude_classify_fn(rubric) if rubric is not None else classify_with_claude
    )

    async def run(job: _LlmJob) -> EvalItem:
        async with slots:
            with for_shipment(job.code):
                result = await classify_email(
                    job.email_id,
                    job.emails,
                    directory,
                    model=model,
                    classify_fn=classify_fn,
                    blocks=job.blocks,
                    rubric=rubric,
                )
        return EvalItem(
            code=job.code,
            number=job.number,
            email_id=job.email_id,
            gold=job.gold,
            code_prediction=job.code_prediction,
            result=result,
        )

    return list(await asyncio.gather(*(run(job) for job in jobs)))


def _write_llm_eval(
    items: list[EvalItem],
    data_dir: Path,
    model: str,
    split: EvalSplit,
    rubric: Rubric | None = None,
) -> Path:
    """Ghi kết quả từng email để so sánh trước/sau khi đổi prompt; file nằm ngoài git.

    `split` và `rubric_version` ở cấp file để `rubric distill --errors` kiểm tra nguồn lỗi.
    """
    folder = data_dir / "llm_eval"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = folder / f"{stamp}.json"
    payload = {
        "model": model,
        "prompt_version": PROMPT_VERSION,
        "split": split.value,
        "rubric_version": rubric.meta.version if rubric else None,
        "items": [item.model_dump(mode="json") for item in items],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


class _DevData(NamedTuple):
    """Dữ liệu dev từ DB cho rubric: shipment dev, nhãn, email giữ riêng."""

    shipments: list[ShipmentDetail]
    labels: dict[int, Channel]
    holdout_email_ids: frozenset[int]
    signatures: dict[str, SignatureFields]


def _load_dev_data() -> _DevData:
    """Đọc shipment gold: dev (`holdout=false`) kèm nhãn, và id mọi email của shipment giữ riêng."""
    with make_dict_connection(DatabaseConfig.from_env().database_url) as conn:
        if pending_migrations(conn):
            _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
        gold, repository = GoldRepository(conn), ShipmentRepository(conn)
        dev: list[ShipmentDetail] = []
        labels: dict[int, Channel] = {}
        holdout: set[int] = set()
        for listed in gold.list_gold_shipments():
            detail = repository.get_shipment_detail(listed.code)
            if detail is None:
                continue
            if listed.holdout:
                holdout.update(email.id for email in detail.emails)
            else:
                dev.append(detail)
                labels.update(gold.get_labels(listed.code))
        signatures = _stored_signatures(conn)
    ordered = sorted(dev, key=lambda d: d.code)
    return _DevData(ordered, labels, frozenset(holdout), signatures)


def _read_errors_file(path: Path, from_version: str) -> list[EvalItem]:
    """Đọc file `llm_eval` cho vòng sửa; chỉ nhận file chạy trên dev với rubric `from_version`."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        _fail(f"Không có file {path}")
    except json.JSONDecodeError:
        _fail(f"File {path} không phải JSON")
    if payload.get("split") != EvalSplit.DEV.value:
        _fail(
            f"File lỗi chạy trên split {payload.get('split')!r}, chỉ nhận `dev`:"
            " số trên giữ riêng không được đưa ngược cho Opus."
        )
    items = [EvalItem.model_validate(raw) for raw in payload.get("items", [])]
    versions = {payload.get("rubric_version")} | {i.result.rubric_version for i in items}
    if versions != {from_version}:
        _fail(f"File lỗi chạy với rubric khác --from {from_version}.")
    return items


def _dev_errors(items: list[EvalItem], shipments: list[ShipmentDetail]) -> list[DevError]:
    """Email Haiku gán sai hoặc uncertain, đổi `(mã, #n)` sang chỉ số dev như `build_dev_set`."""
    index = {detail.code: k for k, detail in enumerate(shipments, start=1)}
    errors: list[DevError] = []
    for item in items:
        if item.llm_correct:
            continue
        if item.code not in index:
            _fail(f"File lỗi có email của {item.code}, không thuộc bộ dev hiện tại.")
        errors.append(
            DevError(
                ref=dev_ref(index[item.code], item.number),
                gold=item.gold.value,
                predicted=item.result.group or "uncertain",
                rules=item.result.rules,
                reason=item.result.reason or "",
            )
        )
    return errors


def _known_key(key: str, directory: PartyDirectory) -> bool:
    probe = key if "@" in key else f"probe@{key}"
    return directory.channel_of(probe) is not None


@rubric_app.command("distill")
def rubric_distill(
    from_version: Annotated[
        str | None, typer.Option("--from", help="Rubric cũ (vNNN) cho vòng sửa.")
    ] = None,
    errors_file: Annotated[
        Path | None,
        typer.Option("--errors", help="File llm_eval chạy trên --split dev với rubric --from."),
    ] = None,
    model: Annotated[str, typer.Option("--model", help="Model viết rubric.")] = (
        DEFAULT_DISTILL_MODEL
    ),
) -> None:
    """Opus đọc email dev có nhãn, viết rubric version mới và đề xuất domain.

    Gửi nội dung email dev cho Claude (được phép theo CLAUDE.md); email giữ riêng không được gửi.
    Ghi `vNNN.md` và `vNNN.domains.json` vào `<DATA_DIR>/rubrics/classification/`; không in nội
    dung rubric, hãy mở file để đọc.
    """
    with _friendly_errors():
        if errors_file is not None and from_version is None:
            _fail("--errors cần --from (rubric đã dùng khi đo lỗi).")
        data_dir = SyncConfig.from_env().data_dir
        folder = _rubrics_dir(data_dir)
        previous = _load_rubric_or_fail(data_dir, from_version) if from_version else None
        eval_items = (
            _read_errors_file(errors_file, from_version)
            if errors_file is not None and from_version
            else None
        )
        data = _load_dev_data()
        directory = load_party_directory()
        dev = build_dev_set(
            data.shipments, data.labels, data.holdout_email_ids, directory, data.signatures
        )
        if not dev:
            _fail("Chưa có email dev nào có nhãn.")
        errors = _dev_errors(eval_items, data.shipments) if eval_items is not None else None
        forbidden = forbidden_terms([e for d in data.shipments for e in d.emails], directory)
        try:
            rubric, proposals, notes = asyncio.run(
                distill_rubric(
                    dev,
                    model=model,
                    distill_fn=distill_with_claude,
                    forbidden=forbidden,
                    previous=previous,
                    errors=errors,
                )
            )
        except RubricError as exc:
            _fail(f"Rubric model viết không đạt kiểm tra, không ghi file: {exc}")
        version = next_version(folder)
        meta = rubric.meta.model_copy(update={"version": version, "parent": from_version})
        rubric = rubric.model_copy(update={"meta": meta})
        proposals = [p for p in proposals if not _known_key(p.key, directory)]
        path = save_rubric(rubric, folder)
        domains = {
            "version": version,
            "dev_codes": {str(k): d.code for k, d in enumerate(data.shipments, start=1)},
            "notes": notes,
            "proposals": [p.model_dump(mode="json") for p in proposals],
        }
        (folder / f"{version}.domains.json").write_text(
            json.dumps(domains, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        typer.echo(
            f"Rubric {version}: {len(rubric.rule_ids)} luật, {len(proposals)} đề xuất domain"
            f" ({len(dev)} email dev).\nFile: {path}"
        )


@rubric_app.command("check")
def rubric_check(version: str = typer.Argument(..., help="Version rubric, ví dụ v002.")) -> None:
    """Kiểm tra lại rubric (sau khi sửa tay): định dạng, mã luật, độ dài, tên khách."""
    with _friendly_errors():
        folder = _rubrics_dir(SyncConfig.from_env().data_dir)
        try:
            rubric = load_rubric(folder, version)
            previous = None
            if rubric.meta.parent and (folder / f"{rubric.meta.parent}.md").is_file():
                previous = load_rubric(folder, rubric.meta.parent)
            data = _load_dev_data()
            emails = [e for d in data.shipments for e in d.emails]
            validate_rubric(rubric, forbidden_terms(emails, load_party_directory()), previous)
        except FileNotFoundError:
            _fail(f"Không có rubric {version}: {folder / f'{version}.md'}")
        except RubricError as exc:
            _fail(f"Rubric {version} không đạt: {exc}")
        typer.echo("OK")


def _example_with_code(example: str, dev_codes: dict[str, str]) -> str:
    """`dev 1#3` → `dev 1#3 (AE-1 #3)` để user mở web."""
    k, _, n = example.removeprefix("dev ").partition("#")
    code = dev_codes.get(k.strip())
    return f"{example} ({code} #{n.strip()})" if code else example


def _proposal_entry(proposal: DomainProposal) -> PartyEntry:
    """Khóa bảng tra cho một đề xuất; domain công cộng chỉ nhận theo địa chỉ."""
    party = Channel(proposal.party)
    if "@" in proposal.key:
        return entry_for(proposal.key, party)
    entry = entry_for(f"probe@{proposal.key}", party)
    if entry.kind != "domain":
        raise InvalidEntryError(f"{proposal.key} là domain công cộng, chỉ thêm theo địa chỉ")
    return entry


def _ask_yns(question: str) -> str:
    while True:
        answer = str(typer.prompt(question)).strip().lower()
        if answer in ("y", "n", "s"):
            return answer
        typer.echo("Trả lời y, n hoặc s.")


@rubric_app.command("domains")
def rubric_domains(version: str = typer.Argument(..., help="Version rubric, ví dụ v001.")) -> None:
    """Duyệt từng đề xuất domain của Opus.

    Trả lời `y` để thêm vào bảng tra, `n` để bỏ mục này, `s` để bỏ qua các mục còn lại.
    """
    with _friendly_errors():
        path = _rubrics_dir(SyncConfig.from_env().data_dir) / f"{version}.domains.json"
        if not path.is_file():
            _fail(f"Không có file đề xuất {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        proposals = [DomainProposal.model_validate(raw) for raw in data.get("proposals", [])]
        dev_codes: dict[str, str] = data.get("dev_codes", {})
        directory = load_party_directory()
        pending = [p for p in proposals if not _known_key(p.key, directory)]
        if not pending:
            typer.echo("Không còn đề xuất nào chưa có trong bảng tra.")
            return
        for proposal in pending:
            examples = ", ".join(_example_with_code(e, dev_codes) for e in proposal.examples)
            typer.echo(f"\n{proposal.key} → {proposal.party}: {proposal.reason}")
            typer.echo(f"  ví dụ: {examples or '-'}")
            answer = _ask_yns("Thêm vào bảng tra? (y/n/s)")
            if answer == "s":
                typer.echo("Bỏ qua các đề xuất còn lại.")
                return
            if answer == "n":
                continue
            try:
                add_party_entry(
                    _proposal_entry(proposal), note=f"{date.today():%Y-%m-%d} rubric {version}"
                )
            except (AlreadyKnownError, InvalidEntryError) as exc:
                typer.echo(f"  Không thêm: {exc}")
                continue
            typer.echo("  Đã thêm.")


@classify_app.command("run")
def classify_run(
    rubric_version: Annotated[
        str, typer.Option("--rubric", help="Version rubric đã đo (vNNN); không tự lấy bản mới.")
    ],
    days: Annotated[
        int, typer.Option("--days", min=0, help="Chỉ email gửi trong số ngày này; 0 = tất cả.")
    ] = 14,
    limit: Annotated[
        int, typer.Option("--limit", min=0, help="Số email tối đa mỗi lượt; 0 = không giới hạn.")
    ] = 200,
    model: Annotated[str, typer.Option("--model", help="Model gọi qua Claude.")] = "haiku",
    loop: Annotated[bool, typer.Option("--loop", help="Lặp lại mỗi 5 phút.")] = False,
) -> None:
    """Gán nhóm bằng LLM cho email code bỏ trống, lưu vào PostgreSQL để web hiện.

    Gửi nội dung email cho Claude (được phép theo CLAUDE.md); không gửi email của shipment giữ
    riêng. Chỉ in số đếm.
    """
    with _friendly_errors():
        if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
            _fail("Thiếu CLAUDE_CODE_OAUTH_TOKEN trong .env, không gọi được Claude.")
        database = DatabaseConfig.from_env()
        rubric = _load_rubric_or_fail(SyncConfig.from_env().data_dir, rubric_version)
        if not loop:
            _classify_once(database, rubric, model, days, limit)
            return
    while True:
        try:
            _classify_once(database, rubric, model, days, limit)
        except Exception as exc:  # noqa: BLE001 - loop phải sống qua lỗi tạm thời
            logger.error("Lượt phân nhóm thất bại: %s", type(exc).__name__)
        time.sleep(_CLASSIFY_INTERVAL_SECONDS)


def _classify_once(
    database: DatabaseConfig, rubric: Rubric, model: str, days: int, limit: int
) -> None:
    """Chạy một lượt: chọn email còn thiếu, gọi model, lưu, in số đếm."""
    with make_dict_connection(database.database_url) as conn:
        if pending_migrations(conn):
            _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
        directory = load_party_directory()  # đọc lại mỗi lượt: người duyệt có thể vừa bổ sung
        jobs = pending_jobs(conn, directory, now=datetime.now(UTC), days=days, limit=limit)
        signatures = _job_signatures(conn, jobs)
        summary = asyncio.run(
            run_jobs(
                jobs,
                directory,
                model=model,
                rubric=rubric,
                classify_fn=make_claude_classify_fn(rubric),
                save=AiGroupRepository(conn).save,
                parallel=_LLM_PARALLEL,
                signatures=signatures,
            )
        )
    typer.echo(
        f"Cần AI {len(jobs)} email: classified={summary.classified}"
        f" uncertain={summary.uncertain} error={summary.error}"
        + (" aborted (nhiều lỗi liên tiếp, sẽ thử lại lượt sau)" if summary.aborted else "")
    )


def _stored_signatures(conn: Connection[DictRow]) -> dict[str, SignatureFields]:
    """Mọi chữ ký đã rút: các lệnh đo và đúc kết dùng cùng input với lúc chạy thật."""
    repository = SignatureRepository(conn)
    return repository.get(sorted(repository.all_keys()))


def _extract_signatures(
    repository: SignatureRepository, pending: list[tuple[str, str]], model: str
) -> ResolveSummary:
    def save(key: str, fields: SignatureFields) -> None:
        repository.save(key, fields, model)

    return asyncio.run(resolve_signatures(pending, extract_with_claude, model, save))


def _job_signatures(conn: Connection[DictRow], jobs: list[Job]) -> dict[str, SignatureFields]:
    """Rút chữ ký còn thiếu cho email của lượt chạy; lỗi ở đây không được dừng phân nhóm."""
    try:
        repository = SignatureRepository(conn)
        known = repository.all_keys()
        pending: dict[str, str] = {}
        for job in jobs:
            email = next(e for e in job.emails if e.id == job.email_id)
            only = {email.id, *(e.id for e in lookback_chain(email, job.emails, MAX_LOOKBACK))}
            pending.update(pending_blocks(job.emails, known, only=only))
        if pending:
            _extract_signatures(repository, list(pending.items()), _SIGNATURE_MODEL)
        return _stored_signatures(conn)
    except Exception as exc:  # noqa: BLE001 - thiếu chữ ký thì input giữ nguyên khối
        logger.warning("Không rút được chữ ký: %s", type(exc).__name__)
        return {}


@clean_app.command("signatures")
def clean_signatures(
    days: Annotated[
        int, typer.Option("--days", min=0, help="Chỉ email gửi trong số ngày này; 0 = tất cả.")
    ] = 14,
    limit: Annotated[
        int, typer.Option("--limit", min=0, help="Số khối chữ ký tối đa; 0 = không giới hạn.")
    ] = 200,
    model: Annotated[str, typer.Option("--model", help="Model gọi qua Claude.")] = (
        _SIGNATURE_MODEL
    ),
) -> None:
    """Rút tên, công ty, địa chỉ, điện thoại từ chữ ký của mọi người gửi bằng LLM.

    Chỉ gửi khối chữ ký cho Claude; mỗi khối gọi một lần. Chỉ in số đếm.
    """
    with _friendly_errors():
        if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
            _fail("Thiếu CLAUDE_CODE_OAUTH_TOKEN trong .env, không gọi được Claude.")
        since = datetime.now(UTC) - timedelta(days=days) if days else None
        with make_dict_connection(DatabaseConfig.from_env().database_url) as conn:
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
            shipments, repository = ShipmentRepository(conn), SignatureRepository(conn)
            known = repository.all_keys()
            pending: dict[str, str] = {}
            for listed in shipments.list_shipments():
                detail = shipments.get_shipment_detail(listed.code)
                if detail is None:
                    continue
                only = {
                    e.id
                    for e in detail.emails
                    if since is None or (e.sent_at is not None and e.sent_at >= since)
                }
                pending.update(pending_blocks(detail.emails, known, only=only))
                if limit and len(pending) >= limit:
                    break
            chosen = list(pending.items())[: limit or None]
            summary = _extract_signatures(repository, chosen, model)
    typer.echo(f"Chữ ký: extracted={summary.extracted} empty={summary.empty} error={summary.error}")


@classify_app.command("report")
def classify_report() -> None:
    """So kết quả AI đã lưu với nhãn người duyệt; chỉ in số đếm."""
    with _friendly_errors():
        with make_dict_connection(DatabaseConfig.from_env().database_url) as conn:
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
            rows = AiGroupRepository(conn).list_labeled()
        typer.echo(format_ai_report(rows))


def _cleaned_texts(conn: Connection[DictRow], emails: list[EmailView]) -> dict[int, str]:
    """Nội dung model nhận của từng email, cho trang shipment; chỉ đọc, không gọi model."""
    blocks = build_email_blocks(emails, load_party_directory(), signatures=_stored_signatures(conn))
    return {email_id: block.text for email_id, block in blocks.items()}


@pickup_app.command("extract")
def pickup_extract(
    code: str = typer.Argument(..., help="Mã shipment."),
    model: Annotated[str, typer.Option("--model", help="Model gọi qua Claude.")] = PICKUP_MODEL,
) -> None:
    """Trích xuất kiện hàng và địa chỉ lấy hàng từ email shipper, lưu vào PostgreSQL.

    Gửi email (và PDF khi thiếu thông tin) cho Claude; in kết quả ra terminal.
    """
    with _friendly_errors():
        if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
            _fail("Thiếu CLAUDE_CODE_OAUTH_TOKEN trong .env, không gọi được Claude.")
        database = DatabaseConfig.from_env()
        data = _load_pickup_input(database, code.upper())
        try:
            info = asyncio.run(extract_pickup(data, model))
        except RuntimeError as exc:
            _fail(str(exc))
        _save_pickup(database, data.code, info, model)
        typer.echo(format_pickup(info, data.email_ids))


def _load_pickup_input(database: DatabaseConfig, code: str) -> PickupInput:
    data_dir = SyncConfig.from_env().data_dir
    with make_dict_connection(database.database_url) as conn:
        if pending_migrations(conn):
            _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
        detail = ShipmentRepository(conn).get_shipment_detail(code)
        if detail is None:
            _fail(f"Không có shipment {code}.")
        data = _build_pickup(conn, detail, data_dir)
    if data is None:
        _fail(f"{code} chưa có email nhóm shipper gửi đến. Chọn Nhóm đúng trên web rồi chạy lại.")
    return data


def _build_pickup(
    conn: psycopg.Connection[DictRow], detail: ShipmentDetail, data_dir: Path
) -> PickupInput | None:
    return build_pickup_input(
        detail,
        gold=GoldRepository(conn).get_labels(detail.code),
        ai=AiGroupRepository(conn).get_for_shipment(detail.code),
        directory=load_party_directory(),
        signatures=_stored_signatures(conn),
        candidates=PickupRepository(conn).attachments_for([e.id for e in detail.emails]),
        load_bytes=lambda sha: attachment_path(data_dir, sha).read_bytes(),
    )


def _save_pickup(database: DatabaseConfig, code: str, info: PickupInfo, model: str) -> None:
    with make_dict_connection(database.database_url) as conn:
        PickupRepository(conn).save_result(
            code,
            info,
            model=model,
            prompt_version=PICKUP_PROMPT_VERSION,
            guide_version=guide_version(),
        )


@pickup_app.command("destination")
def pickup_destination(
    code: Annotated[str, typer.Argument(help="Mã shipment, ví dụ AE-49489.")],
) -> None:
    """Kho giao hàng: sân bay đi trong báo giá gửi agency, tra bảng kho (không gọi model)."""
    with _friendly_errors():
        with make_dict_connection(DatabaseConfig.from_env().database_url) as conn:
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
            detail = ShipmentRepository(conn).get_shipment_detail(code)
            if detail is None:
                _fail(f"Không có shipment {code}.")
            ordered = sorted(detail.emails, key=lambda e: (e.sent_at or _EPOCH, e.id))
            result = shipment_destination(
                dict(enumerate(ordered, start=1)),
                gold=GoldRepository(conn).get_labels(detail.code),
                directory=load_party_directory(),
                ai=AiGroupRepository(conn).get_for_shipment(detail.code),
                warehouses=WarehouseRepository(conn).list_all(),
            )
        typer.echo(_format_destination(detail.code, result))


def _format_destination(code: str, result: Destination) -> str:
    lines = [code]
    if result.source_number is not None:
        lines = [
            f"{code}: sân bay đi {' / '.join(result.airports)} (email #{result.source_number})"
        ]
    if result.problem:
        lines.append(result.problem)
    for w in result.warehouses:
        lines.append(f"Kho: {w.name}, {w.street}, {w.city}, {w.state} {w.zip_code}")
        lines.append(f"Liên hệ: {', '.join(w.emails)}")
    return "\n".join(lines)


@pickup_app.command("run")
def pickup_run(
    loop: Annotated[bool, typer.Option("--loop", help="Chờ yêu cầu mới, hỏi mỗi 5 giây.")] = False,
    model: Annotated[str, typer.Option("--model", help="Model gọi qua Claude.")] = PICKUP_MODEL,
) -> None:
    """Xử lý các yêu cầu trích xuất bấm từ web (service `extract`).

    Gửi email (và PDF khi thiếu thông tin) cho Claude; chỉ log mã shipment và loại lỗi.
    """
    with _friendly_errors():
        if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
            _fail("Thiếu CLAUDE_CODE_OAUTH_TOKEN trong .env, không gọi được Claude.")
        database = DatabaseConfig.from_env()
        data_dir = SyncConfig.from_env().data_dir
        with make_dict_connection(database.database_url) as conn:
            if pending_migrations(conn):
                _fail("Database chưa có đủ bảng. Chạy `falcon db migrate` trước.")
        if not loop:
            _process_pickup_requests(database, data_dir, model)
            return
    while True:
        try:
            _process_pickup_requests(database, data_dir, model)
        except Exception as exc:  # noqa: BLE001 - loop phải sống qua lỗi tạm thời
            logger.error("Lượt xử lý yêu cầu pickup thất bại: %s", type(exc).__name__)
        time.sleep(_PICKUP_POLL_SECONDS)


def _process_pickup_requests(database: DatabaseConfig, data_dir: Path, model: str) -> None:
    """Làm lần lượt cho đến khi hết yêu cầu đang chờ."""
    while True:
        with make_dict_connection(database.database_url) as conn:
            code = PickupRepository(conn).claim_next()
        if code is None:
            return
        try:
            error = _run_pickup_request(database, data_dir, code, model)
        except Exception as exc:  # noqa: BLE001 - một shipment lỗi không được chặn shipment khác
            # Không chép thông điệp: có thể chứa nội dung email.
            error = f"Không trích xuất được {code}: {type(exc).__name__}"
        with make_dict_connection(database.database_url) as conn:
            if error is None:
                PickupRepository(conn).finish(code)
            else:
                PickupRepository(conn).fail(code, error)
        logger.info("Pickup %s: %s", code, "xong" if error is None else "lỗi")


def _run_pickup_request(
    database: DatabaseConfig, data_dir: Path, code: str, model: str
) -> str | None:
    """Trích xuất và lưu một shipment; trả thông báo lỗi để hiện trên web, `None` nếu xong."""
    with make_dict_connection(database.database_url) as conn:
        detail = ShipmentRepository(conn).get_shipment_detail(code)
        if detail is None:
            return f"Không có shipment {code}."
        data = _build_pickup(conn, detail, data_dir)
    if data is None:
        return "Chưa có email nhóm shipper gửi đến."
    try:
        info = asyncio.run(extract_pickup(data, model))
    except RuntimeError as exc:  # thông báo của `extract_pickup` chỉ có mã và loại lỗi
        return str(exc)
    _save_pickup(database, data.code, info, model)
    return None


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
        web_app = create_app(
            pool, config.data_dir, config.interval_seconds, cleaned_texts=_cleaned_texts
        )
        uvicorn.run(web_app, host=host, port=port)


if __name__ == "__main__":
    sys.exit(app())

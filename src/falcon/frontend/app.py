"""FastAPI app: danh sách shipment, chi tiết shipment, tải file đính kèm."""

import logging
import re
from collections import Counter
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import parse_qs, quote

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from psycopg import Connection
from psycopg.rows import DictRow
from psycopg_pool import ConnectionPool

from falcon.backend import ShipmentRepository
from falcon.backend.portals.base import FREIGHT_CLASSES
from falcon.backend.shipments import Channel, load_party_directory
from falcon.backend.shipments.ai_groups import AiGroupRepository
from falcon.backend.shipments.destination import Destination, shipment_destination
from falcon.backend.shipments.gold import GoldRepository
from falcon.backend.shipments.models import (
    INLINE_IMAGE_TYPES,
    EmailView,
    ShipmentDetail,
    ShipmentSummary,
    StoredAttachment,
)
from falcon.backend.shipments.parties import group_email
from falcon.backend.shipments.parties_edit import (
    AlreadyKnownError,
    InvalidEntryError,
    PartyEntry,
    add_party_entry,
    entry_for,
    parties_path,
    plan_auto_add,
    remove_party_entry,
)
from falcon.backend.shipments.pickup import PickupRepository
from falcon.backend.shipments.quote_progress import (
    live_frame,
    progress_shot,
    read_progress,
    reset_progress,
)
from falcon.backend.shipments.quote_requests import (
    QuoteDraft,
    QuoteRequestRepository,
    next_business_day,
    quote_draft,
)
from falcon.backend.shipments.quotes import QuoteRepository, quote_shots
from falcon.backend.shipments.truckers import load_recommended_truckers
from falcon.backend.shipments.warehouses import WarehouseRepository
from falcon.backend.storage.attachments import attachment_path
from falcon.frontend.channel_view import CONFLICT, UNKNOWN, ChannelView, build_channel_view
from falcon.frontend.formatting import (
    contacts,
    describe_sync,
    display_name,
    email_document,
    file_attachments,
    file_extension,
    format_datetime,
    format_full_datetime,
    format_row_time,
    format_size,
    group_emails_by_day,
    stale_after,
)
from falcon.frontend.pickup_view import (
    DestinationView,
    PickupView,
    QuoteForm,
    QuotesView,
    ShotView,
    build_pickup_view,
    destination_view,
    quotes_view,
)
from falcon.frontend.unassigned_kinds import KIND_LABELS, unassigned_kind
from falcon.frontend.weekly import group_by_week, week_bounds, week_label, week_start

_TEMPLATES_DIR = Path(__file__).parent / "templates"
_STATIC_DIR = Path(__file__).parent / "static"
_UNSAFE_FILENAME_CHARS = re.compile(r'[\x00-\x1f\x7f/\\"]')
_MAX_BIGINT = 2**63 - 1
# Loại file mở ngay trên trình duyệt, suy từ đuôi file (người gửi hay khai
# `application/octet-stream`). Tuyệt đối không thêm HTML, SVG, XML: chạy được script.
_VIEWABLE_TYPES = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "bmp": "image/bmp",
    "webp": "image/webp",
    "txt": "text/plain; charset=utf-8",
    "csv": "text/plain; charset=utf-8",
    "log": "text/plain; charset=utf-8",
}
UNASSIGNED_LIMIT = 5000
AttachmentId = Annotated[int, PathParam(ge=1, le=_MAX_BIGINT)]

_EPOCH = datetime.min.replace(tzinfo=UTC)


def sanitize_filename(filename: str) -> str:
    """Làm sạch tên file gửi kèm Content-Disposition.

    Args:
        filename: Tên file do người gửi đặt (không tin cậy).

    Returns:
        Tên không chứa dấu phân cách đường dẫn, dấu nháy hay ký tự điều khiển;
        `attachment` nếu rỗng.

    """
    cleaned = _UNSAFE_FILENAME_CHARS.sub("_", filename).strip(" .")
    return cleaned or "attachment"


def _redirect_target(shipments: list[ShipmentSummary], query: str) -> str | None:
    """Chọn shipment cần nhảy thẳng tới khi filter chỉ ra một lô hàng.

    Args:
        shipments: Kết quả filter.
        query: Chuỗi filter người dùng gõ.

    Returns:
        Mã shipment chuẩn trong DB nếu `query` trùng đúng một mã (không phân biệt
        hoa/thường) hoặc filter chỉ còn một kết quả; ngược lại `None`. Không có `query`
        thì không bao giờ nhảy, để `/` luôn là trang danh sách.

    """
    wanted = query.strip().casefold()
    if not wanted:
        return None
    for shipment in shipments:
        if shipment.code.casefold() == wanted:
            return shipment.code
    if len(shipments) == 1:
        return shipments[0].code
    return None


_GOLD_PARTIES = (
    Channel.SHIPPER,
    Channel.AGENCY,
    Channel.AIRLINE,
    Channel.WAREHOUSE,
    Channel.TRUCKER,
    Channel.INTERNAL,
)
_GOLD_VALUES = frozenset(c.value for c in _GOLD_PARTIES)


def _accept_groups(channel_by_email: dict[int, str], labels: dict[int, str]) -> dict[int, str]:
    """Email mà "Đúng hết" sẽ gán nhãn: đã có nhóm (code hoặc AI chắc) và chưa có nhãn."""
    return {
        email_id: key
        for email_id, key in channel_by_email.items()
        if key not in (UNKNOWN, CONFLICT) and email_id not in labels
    }


async def _form_value(request: Request, name: str) -> str | None:
    """Đọc một trường form urlencoded; `None` khi không có.

    Đọc tay thay vì `Form(...)` để không phụ thuộc `python-multipart` (spec mục 8: không thêm
    thư viện).
    """
    values = parse_qs((await request.body()).decode("utf-8", "replace"), keep_blank_values=True)
    return values[name][0] if name in values else None


def _party_from_form(value: str | None) -> Channel:
    """Nhóm từ form; 422 nếu không thuộc 6 nhóm."""
    if value not in _GOLD_VALUES:
        raise HTTPException(status_code=422, detail="Invalid group")
    return Channel(value)


def _find_email(emails: list[EmailView], raw_id: str | None) -> EmailView:
    """Email của shipment theo `email_id` trong form; 422 nếu không phải số, 404 nếu không có."""
    try:
        email_id = int(raw_id or "")
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid email_id") from None
    for email in emails:
        if email.id == email_id:
            return email
    raise HTTPException(status_code=404, detail="Email not found")


def _unknown_in_order(email: EmailView, unknown: list[str]) -> list[str]:
    """Địa chỉ lạ theo thứ tự xuất hiện trong From, To, Cc."""
    wanted = set(unknown)
    ordered: list[str] = []
    for raw in (email.from_addr, *email.to_addrs, *email.cc_addrs):
        address = raw.strip().lower()
        if address in wanted and address not in ordered:
            ordered.append(address)
    return ordered


def _entry_json(entry: PartyEntry) -> dict[str, str]:
    return {"kind": entry.kind, "value": entry.value, "party": entry.party.value}


logger = logging.getLogger(__name__)

CleanedTexts = Callable[[Connection[DictRow], list[EmailView]], Mapping[int, str]]
"""`(conn, emails) -> {email_id: bản đã làm sạch}`; `cli` truyền vào (web không import agent)."""


def _cleaned(
    cleaned_texts: CleanedTexts | None, conn: Connection[DictRow], emails: list[EmailView]
) -> Mapping[int, str]:
    """Lỗi làm sạch không được làm hỏng trang."""
    if cleaned_texts is None:
        return {}
    try:
        return cleaned_texts(conn, emails)
    except Exception as exc:  # noqa: BLE001 - chỉ là phần xem thêm
        # Không log thông điệp: có thể chứa nội dung email.
        logger.warning("Không làm sạch được email để hiện: %s", type(exc).__name__)
        return {}


def _number_emails(emails: list[EmailView]) -> dict[int, int]:
    """Số thứ tự #n theo thời gian, như `parties eval`/`llm-eval` in ra."""
    ordered = sorted(emails, key=lambda e: (e.sent_at or _EPOCH, e.id))
    return {e.id: n for n, e in enumerate(ordered, start=1)}


def _pickup_view(conn: Connection[DictRow], detail: ShipmentDetail, data_dir: Path) -> PickupView:
    repo = PickupRepository(conn)
    view = build_pickup_view(
        repo.get(detail.code), repo.get_request(detail.code), _number_emails(detail.emails)
    )
    view.destination = _destination_view(conn, detail)
    view.quote_form = _quote_form(conn, detail)
    view.quotes = _quotes_view(conn, detail, data_dir)
    return view


def _destination(
    conn: Connection[DictRow], detail: ShipmentDetail
) -> tuple[Destination, dict[int, int]]:
    """Kho giao của lô và bảng `#n -> email_id`."""
    email_ids = {n: email_id for email_id, n in _number_emails(detail.emails).items()}
    by_id = {e.id: e for e in detail.emails}
    result = shipment_destination(
        {n: by_id[email_id] for n, email_id in email_ids.items()},
        gold=GoldRepository(conn).get_labels(detail.code),
        directory=load_party_directory(),
        ai=AiGroupRepository(conn).get_for_shipment(detail.code),
        warehouses=WarehouseRepository(conn).list_all(),
    )
    return result, email_ids


def _destination_view(conn: Connection[DictRow], detail: ShipmentDetail) -> DestinationView | None:
    """Lỗi tra kho không được làm hỏng phần pickup."""
    try:
        return destination_view(*_destination(conn, detail))
    except Exception as exc:  # noqa: BLE001 - chỉ là mục xem thêm
        logger.warning("Không tra được kho giao hàng: %s", type(exc).__name__)
        return None


def _quote_draft(conn: Connection[DictRow], detail: ShipmentDetail) -> QuoteDraft | None:
    record = PickupRepository(conn).get(detail.code)
    if record is None:
        return None
    return quote_draft(detail.code, record.info, _destination(conn, detail)[0])


def _quote_form(conn: Connection[DictRow], detail: ShipmentDetail) -> QuoteForm | None:
    """Lỗi dựng form không được làm hỏng phần pickup."""
    try:
        draft = _quote_draft(conn, detail)
        if draft is None:
            return None
        job = QuoteRequestRepository(conn).get(detail.code)
        return QuoteForm(
            missing=list(draft.missing),
            ship_date=next_business_day(date.today()).isoformat(),
            stackable=draft.stackable,
            freight_class=draft.freight_class,
            classes=list(FREIGHT_CLASSES),
            status=job.status if job else "idle",
            error=job.error if job else "",
        )
    except Exception as exc:  # noqa: BLE001 - chỉ là mục xem thêm
        logger.warning("Không dựng được form lấy giá: %s", type(exc).__name__)
        return QuoteForm(missing=["unreadable data (see the web log)"])


def _quotes_view(
    conn: Connection[DictRow], detail: ShipmentDetail, data_dir: Path
) -> QuotesView | None:
    """Lỗi đọc giá không được làm hỏng phần pickup."""
    try:
        quotes = QuoteRepository(conn).list_for_shipment(detail.code)
        view = quotes_view(quotes, _recommended_truckers())
        base = f"/shipments/{quote(detail.code)}/quote-shots"
        view.shots = [
            ShotView(site=q.site, urls=[f"{base}/{path.name}" for path in paths])
            for q in quotes
            if (paths := quote_shots(data_dir, detail.code, q.site))
        ]
        return view
    except Exception as exc:  # noqa: BLE001 - chỉ là mục xem thêm
        logger.warning("Không đọc được báo giá: %s", type(exc).__name__)
        return None


def _recommended_truckers() -> list[str]:
    """File danh sách hỏng thì vẫn hiện giá, chỉ không đánh dấu."""
    try:
        return load_recommended_truckers()
    except (OSError, ValueError) as exc:
        logger.warning("Không đọc được danh sách trucker: %s", type(exc).__name__)
        return []


def _page_pickup_view(
    conn: Connection[DictRow], detail: ShipmentDetail, data_dir: Path
) -> PickupView | None:
    """Lỗi đọc thông tin pickup không được làm hỏng trang xem mail."""
    try:
        return _pickup_view(conn, detail, data_dir)
    except Exception as exc:  # noqa: BLE001 - chỉ là khung xem thêm
        logger.warning("Không đọc được thông tin pickup: %s", type(exc).__name__)
        return None


def create_app(
    pool: ConnectionPool[Connection[DictRow]],
    data_dir: Path,
    sync_interval_seconds: int = 300,
    cleaned_texts: CleanedTexts | None = None,
) -> FastAPI:
    """Tạo app web.

    Args:
        pool: Pool kết nối (autocommit, row dict) đã mở; người gọi quản lý vòng đời.
        data_dir: Thư mục gốc `DATA_DIR`.
        sync_interval_seconds: Chu kỳ sync, để biết khi nào báo sync bị chậm.
        cleaned_texts: Hàm dựng bản đã làm sạch của các email; `None` thì không hiện.

    Returns:
        App FastAPI với các route GET đồng bộ.

    """
    sync_limit = stale_after(sync_interval_seconds)
    app = FastAPI(title="falcon", docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")
    templates = Jinja2Templates(directory=_TEMPLATES_DIR)
    templates.env.filters.update(
        datetime=format_datetime,
        full_datetime=format_full_datetime,
        filesize=format_size,
        email_document=email_document,
        display_name=display_name,
        file_extension=file_extension,
        row_time=format_row_time,
    )
    templates.env.globals.update(
        contacts=contacts,
        file_attachments=file_attachments,
        group_emails_by_day=group_emails_by_day,
        viewable_extensions=frozenset(_VIEWABLE_TYPES),
    )

    def render(
        request: Request, repo: ShipmentRepository, name: str, context: dict[str, Any]
    ) -> HTMLResponse:
        sync = describe_sync(repo.get_sync_status(), datetime.now(UTC), sync_limit)
        extra = {"sync": sync, "unassigned_unread": repo.count_unassigned_unread()}
        return templates.TemplateResponse(request, name, {**context, **extra})

    def channel_view(
        conn: Connection[DictRow], detail: ShipmentDetail, holdout: bool
    ) -> ChannelView:
        # Giữ riêng: không đọc kết quả AI, vì thấy đáp án của AI khi duyệt làm nhãn đo bị lệch.
        ai = {} if holdout else AiGroupRepository(conn).get_for_shipment(detail.code)
        return build_channel_view(detail.emails, load_party_directory(), ai)

    @app.get("/", response_class=HTMLResponse)
    def list_shipments(request: Request, q: str = Query(default="", max_length=64)) -> Response:
        with pool.connection() as conn:
            repo = ShipmentRepository(conn)
            shipments = repo.list_shipments(q)
            target = _redirect_target(shipments, q)
            if target is not None:
                return RedirectResponse(f"/shipments/{quote(target)}", status_code=303)
            today = date.today()
            monday = week_start(today)
            context = {
                "shipments": shipments,
                "weeks": group_by_week(
                    shipments, today, lambda s: s.latest_sent_at, open_all=bool(q)
                ),
                "q": q,
                "email_total": sum(s.email_count for s in shipments),
                "unread_total": sum(s.unread_count for s in shipments),
            }
            if not q:  # số trên thẻ là của toàn hộp thư, để cạnh danh sách đã lọc sẽ gây nhầm
                context["week_title"] = week_label(monday, today)
                context["this_week"] = repo.week_stats(*week_bounds(monday))
                context["last_week"] = repo.week_stats(*week_bounds(monday - timedelta(days=7)))
            response = render(request, repo, "shipments.html", context)
        # Bấm Back từ trang chi tiết phải tải lại để cập nhật màu đã đọc.
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/shipment-codes")
    def shipment_codes() -> JSONResponse:
        """Danh sách mã lô cho bảng lệnh (Ctrl+K); không có nội dung email."""
        with pool.connection() as conn:
            shipments = ShipmentRepository(conn).list_shipments()
        payload = [
            {
                "code": s.code,
                "email_count": s.email_count,
                "unread_count": s.unread_count,
                "latest_sent_at": s.latest_sent_at.isoformat() if s.latest_sent_at else None,
            }
            for s in shipments
        ]
        # Cache ở trình duyệt đủ ngắn để mở bảng lệnh liên tục không gọi lại DB.
        return JSONResponse(payload, headers={"Cache-Control": "private, max-age=30"})

    @app.get("/shipments/{code}", response_class=HTMLResponse)
    def shipment_detail(request: Request, code: str) -> HTMLResponse:
        with pool.connection() as conn:
            repo = ShipmentRepository(conn)
            detail = repo.get_shipment_detail(code)
            if detail is None:
                raise HTTPException(status_code=404, detail="Shipment not found")
            gold = GoldRepository(conn)
            holdout = gold.is_holdout(code)
            channels = channel_view(conn, detail, holdout)
            labels = {email_id: party.value for email_id, party in gold.get_labels(code).items()}
            accept = _accept_groups(channels.channel_by_email, labels)
            context = {
                "shipment": detail,
                "cleaned": _cleaned(cleaned_texts, conn, detail.emails),
                # Số thứ tự #n như `parties eval`/`llm-eval` in ra, để tìm email theo báo cáo.
                "numbers": _number_emails(detail.emails),
                "pickup": _page_pickup_view(conn, detail, data_dir),
                "today": date.today(),
                "channels": channels,
                "gold": labels,
                "gold_parties": [c.value for c in _GOLD_PARTIES],
                "holdout": holdout,
                "accept_count": len(accept),
                "accept_ai_count": len(accept.keys() & channels.ai_applied_ids),
            }
            return render(request, repo, "shipment_detail.html", context)

    def pickup_fragment(
        request: Request, conn: Connection[DictRow], detail: ShipmentDetail
    ) -> HTMLResponse:
        context = {"shipment": detail, "pickup": _pickup_view(conn, detail, data_dir)}
        return templates.TemplateResponse(request, "_pickup.html", context)

    @app.get("/shipments/{code}/pickup", response_class=HTMLResponse)
    def show_pickup(request: Request, code: str) -> HTMLResponse:
        with pool.connection() as conn:
            return pickup_fragment(request, conn, load_shipment(conn, code))

    @app.post("/shipments/{code}/pickup", response_class=HTMLResponse)
    def request_pickup(request: Request, code: str) -> HTMLResponse:
        with pool.connection() as conn:
            detail = load_shipment(conn, code)
            PickupRepository(conn).request(detail.code)
            return pickup_fragment(request, conn, detail)

    @app.post("/shipments/{code}/pickup/clear", response_class=HTMLResponse)
    def clear_pickup(request: Request, code: str) -> HTMLResponse:
        with pool.connection() as conn:
            detail = load_shipment(conn, code)
            PickupRepository(conn).clear(detail.code)
            for path in (data_dir / "quote_shots" / detail.code.upper()).glob("*.png"):
                path.unlink(missing_ok=True)
            reset_progress(data_dir, detail.code)
            return pickup_fragment(request, conn, detail)

    @app.post("/emails/{email_id}/gold", status_code=204)
    async def set_gold_label(request: Request, email_id: AttachmentId) -> Response:
        value = await _form_value(request, "party")
        if value is None or (value and value not in _GOLD_VALUES):
            raise HTTPException(status_code=422, detail="Invalid group")
        with pool.connection() as conn:
            try:
                GoldRepository(conn).set_label(email_id, Channel(value) if value else None)
            except LookupError:
                raise HTTPException(status_code=404, detail="Email not found") from None
        return Response(status_code=204)

    @app.post("/shipments/{code}/gold/accept")
    def accept_gold_labels(code: str) -> RedirectResponse:
        with pool.connection() as conn:
            detail = ShipmentRepository(conn).get_shipment_detail(code)
            if detail is None:
                raise HTTPException(status_code=404, detail="Shipment not found")
            gold = GoldRepository(conn)
            channels = channel_view(conn, detail, gold.is_holdout(code))
            labels = {email_id: party.value for email_id, party in gold.get_labels(code).items()}
            groups = _accept_groups(channels.channel_by_email, labels)
            try:
                gold.accept_groups(
                    code, {email_id: Channel(key) for email_id, key in groups.items()}
                )
            except LookupError:
                raise HTTPException(status_code=404, detail="Shipment not found") from None
        return RedirectResponse(f"/shipments/{quote(detail.code)}", status_code=303)

    @app.post("/shipments/{code}/gold/holdout")
    async def set_gold_holdout(request: Request, code: str) -> RedirectResponse:
        value = await _form_value(request, "holdout")
        if value not in ("1", "0"):
            raise HTTPException(status_code=422, detail="holdout must be 1 or 0")
        with pool.connection() as conn:
            try:
                GoldRepository(conn).set_holdout(code, value == "1")
            except LookupError:
                raise HTTPException(status_code=404, detail="Shipment not found") from None
        return RedirectResponse(f"/shipments/{quote(code.upper())}", status_code=303)

    def parties_unwritable(error: OSError) -> HTTPException:
        return HTTPException(
            status_code=503,
            detail=f"Could not write the lookup table file {parties_path()}: {error.strerror}",
        )

    def load_shipment(conn: Connection[DictRow], code: str) -> ShipmentDetail:
        detail = ShipmentRepository(conn).get_shipment_detail(code)
        if detail is None:
            raise HTTPException(status_code=404, detail="Shipment not found")
        return detail

    @app.post("/shipments/{code}/parties/auto")
    async def auto_add_party(request: Request, code: str) -> JSONResponse:
        raw_id = await _form_value(request, "email_id")
        with pool.connection() as conn:
            detail = load_shipment(conn, code)
            email = _find_email(detail.emails, raw_id)
            gold = GoldRepository(conn)
            party = gold.get_labels(detail.code).get(email.id)
            holdout = gold.is_holdout(detail.code)
        if party is None:
            raise HTTPException(status_code=409, detail="Email has no label yet")
        if holdout:
            return JSONResponse({"status": "blocked", "entries": []})
        unknown = group_email(email, load_party_directory()).unknown_addresses
        plan = plan_auto_add(_unknown_in_order(email, unknown), party)
        if plan.status == "add":
            try:
                add_party_entry(plan.entries[0], note=f"{date.today():%Y-%m-%d} {detail.code}")
            except AlreadyKnownError:  # request khác (hoặc sửa tay) vừa thêm
                return JSONResponse({"status": "none", "entries": []})
            except OSError as error:
                raise parties_unwritable(error) from None
        status = {"none": "none", "add": "added", "ask": "ask"}[plan.status]
        return JSONResponse({"status": status, "entries": [_entry_json(e) for e in plan.entries]})

    @app.post("/shipments/{code}/parties")
    async def add_party(request: Request, code: str) -> JSONResponse:
        raw_id = await _form_value(request, "email_id")
        address = await _form_value(request, "address")
        party = _party_from_form(await _form_value(request, "party"))
        with pool.connection() as conn:
            detail = load_shipment(conn, code)
            email = _find_email(detail.emails, raw_id)
            holdout = GoldRepository(conn).is_holdout(detail.code)
        try:
            entry = entry_for(address or "", party)
        except InvalidEntryError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        in_email = {a.strip().lower() for a in (email.from_addr, *email.to_addrs, *email.cc_addrs)}
        if (address or "").strip().lower() not in in_email:
            raise HTTPException(status_code=422, detail="Address is not in this email")
        if holdout:
            raise HTTPException(
                status_code=409, detail="Held-out shipment: not added to the lookup table"
            )
        try:
            add_party_entry(entry, note=f"{date.today():%Y-%m-%d} {detail.code}")
        except AlreadyKnownError as error:
            raise HTTPException(status_code=409, detail=str(error)) from None
        except OSError as error:
            raise parties_unwritable(error) from None
        return JSONResponse({"status": "added", "entries": [_entry_json(entry)]})

    @app.post("/shipments/{code}/parties/undo")
    async def undo_party(request: Request, code: str) -> JSONResponse:
        kind = await _form_value(request, "kind")
        value = await _form_value(request, "value")
        party = _party_from_form(await _form_value(request, "party"))
        if kind not in ("domain", "address") or not (value or "").strip():
            raise HTTPException(status_code=422, detail="Invalid kind/value")
        entry = PartyEntry.model_validate({"kind": kind, "value": value, "party": party})
        with pool.connection() as conn:
            load_shipment(conn, code)
        try:
            removed = remove_party_entry(entry)
        except OSError as error:
            raise parties_unwritable(error) from None
        return JSONResponse({"removed": removed})

    @app.get("/unassigned", response_class=HTMLResponse)
    def list_unassigned(
        request: Request,
        q: str = Query(default="", max_length=64),
        kind: str = Query(default="", max_length=32),
    ) -> Response:
        if kind and kind not in KIND_LABELS:
            raise HTTPException(status_code=422, detail="Invalid email type")
        with pool.connection() as conn:
            repo = ShipmentRepository(conn)
            unassigned = repo.list_unassigned(q, UNASSIGNED_LIMIT)
            counts = Counter(unassigned_kind(m.subject) for m in unassigned.items)
            shown = [m for m in unassigned.items if not kind or unassigned_kind(m.subject) == kind]
            context = {
                "unassigned": unassigned,
                "shown": shown,
                "weeks": group_by_week(
                    shown, date.today(), lambda m: m.sent_at, open_all=bool(q or kind)
                ),
                "kinds": [
                    (key.value, label, counts[key])
                    for key, label in KIND_LABELS.items()
                    if counts[key] or key == kind
                ],
                "kind": kind,
                "q": q,
                "limit": UNASSIGNED_LIMIT,
            }
            response = render(request, repo, "unassigned.html", context)
        # Bấm Back từ trang chi tiết phải tải lại để cập nhật dấu đã đọc.
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/unassigned/read")
    def mark_unassigned_read(q: str = Query(default="", max_length=64)) -> RedirectResponse:
        with pool.connection() as conn:
            ShipmentRepository(conn).mark_unassigned_read(q)
        target = f"/unassigned?q={quote(q, safe='')}" if q else "/unassigned"
        return RedirectResponse(target, status_code=303)

    @app.get("/unassigned/{email_id}", response_class=HTMLResponse)
    def unassigned_detail(request: Request, email_id: AttachmentId) -> Response:
        with pool.connection() as conn:
            repo = ShipmentRepository(conn)
            code = repo.get_email_shipment_code(email_id)
            if code is not None:
                return RedirectResponse(f"/shipments/{quote(code)}", status_code=303)
            email = repo.get_unassigned_email(email_id)
            if email is None:
                raise HTTPException(status_code=404, detail="Email not found")
            return render(
                request, repo, "unassigned_detail.html", {"email": email, "today": date.today()}
            )

    @app.post("/emails/{email_id}/read", status_code=204)
    def mark_email_read(email_id: AttachmentId) -> Response:
        with pool.connection() as conn:
            ShipmentRepository(conn).mark_email_read(email_id)
        return Response(status_code=204)

    @app.post("/shipments/{code}/read")
    def mark_shipment_read(code: str) -> RedirectResponse:
        with pool.connection() as conn:
            if not ShipmentRepository(conn).mark_shipment_read(code):
                raise HTTPException(status_code=404, detail="Shipment not found")
        return RedirectResponse(f"/shipments/{quote(code)}", status_code=303)

    @app.post("/shipments/{code}/quotes", response_class=HTMLResponse)
    async def request_quotes(request: Request, code: str) -> HTMLResponse:
        day = await _form_value(request, "ship_date")
        stackable = await _form_value(request, "stackable")
        chosen_class = await _form_value(request, "freight_class")
        try:
            ship_date = date.fromisoformat(day or "")
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid pickup date") from None
        if stackable not in ("yes", "no") or chosen_class not in FREIGHT_CLASSES:
            raise HTTPException(status_code=422, detail="Select class and stackable")
        with pool.connection() as conn:
            detail = load_shipment(conn, code)
            draft = _quote_draft(conn, detail)
            if draft is None or draft.missing:
                raise HTTPException(
                    status_code=422, detail="Not enough information to request quotes"
                )
            QuoteRequestRepository(conn).request(
                draft.request(ship_date, stackable == "yes", chosen_class)
            )
            return pickup_fragment(request, conn, detail)

    @app.get("/shipments/{code}/quote-progress", response_class=HTMLResponse)
    def show_quote_progress(request: Request, code: str) -> HTMLResponse:
        with pool.connection() as conn:
            detail = load_shipment(conn, code)
            job = QuoteRequestRepository(conn).get(detail.code)
        status = "idle" if job is None else job.status
        # Đang chờ chạy thì các bước còn lại là của lần trước.
        steps = [] if status == "pending" else read_progress(data_dir, detail.code)
        context = {
            "shipment": detail,
            "status": status,
            "steps": steps,
            "latest": next((s for s in reversed(steps) if s.shot), None),
        }
        return templates.TemplateResponse(request, "_quote_progress.html", context)

    @app.get("/shipments/{code}/quote-live")
    def quote_live(code: str) -> Response:
        with pool.connection() as conn:
            detail = load_shipment(conn, code)
        image = live_frame(data_dir, detail.code)
        headers = {"Cache-Control": "no-store"}
        if image is None:
            return Response(status_code=204, headers=headers)
        return Response(image, media_type="image/jpeg", headers=headers)

    @app.get("/shipments/{code}/quote-progress/{name}")
    def quote_progress_shot(code: str, name: str) -> FileResponse:
        with pool.connection() as conn:
            detail = load_shipment(conn, code)
        path = progress_shot(data_dir, detail.code, name)
        if path is None:
            raise HTTPException(404)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/shipments/{code}/quote-shots/{name}")
    def quote_shot(code: str, name: str) -> FileResponse:
        # Chỉ trả file do `quote_shots` liệt kê: tên từ URL không được ghép thẳng vào đường dẫn.
        with pool.connection() as conn:
            quotes = QuoteRepository(conn).list_for_shipment(code)
        for q in quotes:
            for path in quote_shots(data_dir, q.shipment, q.site):
                if path.name == name:
                    return FileResponse(
                        path, media_type="image/png", headers={"X-Content-Type-Options": "nosniff"}
                    )
        raise HTTPException(status_code=404, detail="Screenshot not found")

    @app.get("/health")
    def health() -> JSONResponse:
        """Web và database còn chạy không, lượt sync gần nhất ra sao (Docker healthcheck)."""
        with pool.connection() as conn:
            status = ShipmentRepository(conn).get_sync_status()
        sync = describe_sync(status, datetime.now(UTC), sync_limit)
        last_success = status.last_success_at if status else None
        return JSONResponse(
            {
                "web": "ok",
                "sync": "stale" if sync.stale else "ok",
                "last_success_at": last_success.isoformat() if last_success else None,
                "last_error": status.last_error if status else "",
            }
        )

    def find_file(attachment_id: int) -> tuple[StoredAttachment, Path]:
        with pool.connection() as conn:
            stored = ShipmentRepository(conn).get_attachment(attachment_id)
        if stored is None:
            raise HTTPException(status_code=404, detail="Attachment not found")
        path = attachment_path(data_dir, stored.sha256)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Attachment file is missing on disk")
        return stored, path

    @app.get("/attachments/{attachment_id}")
    def download_attachment(attachment_id: AttachmentId) -> FileResponse:
        stored, path = find_file(attachment_id)
        return FileResponse(
            path,
            media_type="application/octet-stream",
            filename=sanitize_filename(stored.filename),
            content_disposition_type="attachment",
            headers={"X-Content-Type-Options": "nosniff"},
        )

    @app.get("/view/{attachment_id}")
    def view_attachment(attachment_id: AttachmentId) -> FileResponse:
        stored, path = find_file(attachment_id)
        extension = file_extension(stored.filename)
        media_type = _VIEWABLE_TYPES.get(extension)
        if media_type is None:
            return download_attachment(attachment_id)
        headers = {"X-Content-Type-Options": "nosniff"}
        if extension != "pdf":  # trình xem PDF của Chrome không chạy trong sandbox
            headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
        return FileResponse(
            path,
            media_type=media_type,
            filename=sanitize_filename(stored.filename),
            content_disposition_type="inline",
            headers=headers,
        )

    @app.get("/inline/{attachment_id}")
    def inline_image(attachment_id: AttachmentId) -> FileResponse:
        stored, path = find_file(attachment_id)
        media_type = stored.content_type.lower()
        if media_type not in INLINE_IMAGE_TYPES:
            raise HTTPException(status_code=404, detail="Not an inline image")
        return FileResponse(
            path,
            media_type=media_type,
            headers={
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; sandbox",
            },
        )

    return app

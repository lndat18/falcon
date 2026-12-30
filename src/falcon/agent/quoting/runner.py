"""Lấy giá cho một yêu cầu: chạy từng web, lưu giá và ảnh, gom lỗi."""

import base64
import logging
import os
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from falcon.agent.quoting.fallback import NOTE, finish_with_agent
from falcon.agent.tracing import for_shipment
from falcon.backend.portals.base import (
    LoginFailed,
    Portal,
    PortalError,
    QuoteRequest,
    StepFailed,
)
from falcon.backend.portals.exfreight import Exfreight
from falcon.backend.portals.myunishippers import MyUnishippers
from falcon.backend.portals.shiprite import ShipRite
from falcon.backend.shipments.quote_progress import (
    Actor,
    add_step,
    clear_live,
    reset_progress,
    write_live,
)
from falcon.backend.shipments.quotes import QuoteOption, QuoteRepository, SiteQuotes, quote_shots
from falcon.backend.storage.connection import make_dict_connection

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext

logger = logging.getLogger(__name__)

PORTALS: tuple[Portal, ...] = (MyUnishippers(), Exfreight(), ShipRite())


class Browser:
    """Giữ một Chrome cho các lần lấy giá; Chrome bị đóng hay crash thì mở lại."""

    def __init__(self, launch: Callable[[], BrowserContext]) -> None:
        """`launch` mở một Chrome mới."""
        self._launch = launch
        self._context: BrowserContext | None = None

    def get(self) -> BrowserContext:
        """Chrome còn sống. Thử mở một tab vì việc đóng cửa sổ chỉ lộ ra khi gọi tới nó."""
        if self._context is not None:
            try:
                self._context.new_page().close()
                return self._context
            except Exception as exc:  # noqa: BLE001 - lỗi nào cũng mở lại
                logger.warning("Chrome đã đóng (%s), mở lại", type(exc).__name__)
                self.close()
        self._context = self._launch()
        return self._context

    def close(self) -> None:
        """Đóng Chrome nếu đang mở; đóng sẵn rồi thì bỏ qua."""
        context, self._context = self._context, None
        if context is not None:
            try:
                context.close()
            except Exception as exc:  # noqa: BLE001 - đã đóng sẵn
                logger.debug("Đóng Chrome lỗi: %s", type(exc).__name__)


def run_request(
    context: BrowserContext,
    request: QuoteRequest,
    database_url: str,
    data_dir: Path,
    model: str | None,
    portals: Sequence[Portal] = PORTALS,
    *,
    minimize: bool = False,
) -> str:
    """Hỏi giá trên mọi web; web lỗi không chặn web khác. Trả chuỗi lỗi (rỗng: đủ cả)."""
    errors = []
    reset_progress(data_dir, request.shipment)
    for portal in portals:
        page = context.new_page()
        if minimize:
            _minimize(context, page)
        report = _reporter(data_dir, request.shipment, portal, page)
        show_live = _stream(context, page, portal, data_dir, request.shipment)

        def step(actor: Actor, text: str, shot: bool, record=report, show_live=show_live) -> None:  # type: ignore[no-untyped-def]
            show_live(shot)  # bước đăng nhập (shot=False) thì ngừng chiếu; agent làm thì chiếu
            record(actor, text, shot)

        portal.listener = lambda text, shot, step=step: step("code", text, shot)
        try:
            options, note = _quote_one(page, portal, request, model, step)
            with make_dict_connection(database_url) as conn:
                QuoteRepository(conn).save(
                    SiteQuotes(
                        shipment=request.shipment,
                        site=portal.site,
                        quoted_at=datetime.now(UTC),
                        ship_date=request.ship_date,
                        inputs=request.summary(),
                        note=note,
                        options=options,
                    )
                )
            _save_shots(data_dir, request.shipment, portal, page)
            report("code", f"done: {len(options)} rates", True)
            logger.info("%s %s: %d rates", request.shipment, portal.site, len(options))
        except PortalError as error:
            errors.append(f"{portal.site}: {error}")
            report("code", f"error: {error}", not isinstance(error, LoginFailed))
        except Exception as exc:  # noqa: BLE001 - không chép thông điệp: có thể chứa bí mật
            errors.append(f"{portal.site}: error {type(exc).__name__}")
            report("code", f"error {type(exc).__name__}", False)
        finally:
            portal.listener = None
            show_live(False)  # tab để mở cho user xem lại, nhưng thôi chiếu
    for message in errors:
        logger.warning("%s %s", request.shipment, message)
    return "; ".join(errors)


def _reporter(  # type: ignore[no-untyped-def]
    data_dir: Path, shipment: str, portal: Portal, page
) -> Callable[[Actor, str, bool], None]:
    """Hàm ghi một bước của web này; ghi lỗi không được làm hỏng việc lấy giá."""

    def report(actor: Actor, text: str, shot: bool) -> None:
        image = _capture(portal, page) if shot else None
        try:
            add_step(data_dir, shipment, portal.site, actor, text, image)
        except OSError as exc:
            logger.warning("Không ghi được tiến trình: %s", type(exc).__name__)

    return report


def _stream(  # type: ignore[no-untyped-def]
    context: BrowserContext, page, portal: Portal, data_dir: Path, shipment: str
) -> Callable[[bool], None]:
    """Chiếu trực tiếp trang này cho web. Trả hàm bật/tắt; ban đầu tắt (chưa qua đăng nhập).

    Khung hình chỉ đến khi luồng này đang gọi Playwright, đúng lúc trang đang thay đổi.
    """
    on = False
    # Đo để biết hình trực tiếp có bị trễ không: số khung và quãng đứng hình dài nhất.
    frames, longest, last = 0, 0.0, 0.0

    def switch(value: bool) -> None:
        nonlocal on, frames, longest, last
        if value and not on:
            last = time.monotonic()
        on = value
        if not value:
            if frames:
                logger.info(
                    "%s: %d khung hình, đứng lâu nhất %.1f giây", portal.site, frames, longest
                )
                frames, longest = 0, 0.0
            clear_live(data_dir, shipment)  # không để hình web trước đứng lại

    try:
        session = context.new_cdp_session(page)

        def frame(event) -> None:  # type: ignore[no-untyped-def]
            nonlocal frames, longest, last
            try:
                session.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})
                if (
                    on
                    and urlsplit(page.url).hostname == urlsplit(portal.url).hostname
                    # Phiên hết giữa chừng: trang đăng nhập hiện lại thì không chiếu.
                    and not page.locator(portal.login_marker).first.is_visible()
                ):
                    write_live(data_dir, shipment, base64.b64decode(event["data"]))
                    now = time.monotonic()
                    frames, longest, last = frames + 1, max(longest, now - last), now
            except Exception as exc:  # noqa: BLE001 - hình chỉ để xem
                logger.debug("Mất một khung hình: %s", type(exc).__name__)

        session.on("Page.screencastFrame", frame)
        session.send("Page.startScreencast", {"format": "jpeg", "quality": 60, "maxWidth": 1440})
    except Exception as exc:  # noqa: BLE001 - không chiếu được thì vẫn lấy giá
        logger.warning("Không chiếu trực tiếp được: %s", type(exc).__name__)
    return switch


def _capture(portal: Portal, page) -> bytes | None:  # type: ignore[no-untyped-def]
    """Ảnh màn hình hiện tại; không chụp trang đăng nhập hay trang ngoài web này."""
    try:
        if urlsplit(page.url).hostname != urlsplit(portal.url).hostname:
            return None
        if page.locator(portal.login_marker).first.is_visible():
            return None
        image: bytes = page.screenshot(type="jpeg", quality=60, timeout=10_000)
        return image
    except Exception as exc:  # noqa: BLE001 - ảnh chỉ để xem
        logger.debug("Không chụp được bước: %s", type(exc).__name__)
        return None


def _minimize(context: BrowserContext, page) -> None:  # type: ignore[no-untyped-def]
    """Thu nhỏ cửa sổ Chrome cho khỏi vướng; không được thì để nguyên."""
    try:
        session = context.new_cdp_session(page)
        window = session.send("Browser.getWindowForTarget")["windowId"]
        session.send(
            "Browser.setWindowBounds", {"windowId": window, "bounds": {"windowState": "minimized"}}
        )
    except Exception as exc:  # noqa: BLE001 - chỉ để tiện
        logger.debug("Không thu nhỏ được cửa sổ: %s", type(exc).__name__)


def _quote_one(  # type: ignore[no-untyped-def]
    page,
    portal: Portal,
    request: QuoteRequest,
    model: str | None,
    report: Callable[[Actor, str, bool], None],
) -> tuple[list[QuoteOption], str]:
    try:
        portal.open(page)
        options = portal.quote(page, request)
        if not options:
            raise StepFailed("read rates")
        return options, portal.note
    except StepFailed as failed:
        if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
            raise
        logger.warning("%s: %s, gọi agent", portal.site, failed)
        report("code", f"stuck at step {failed.step}, handing over to Agent", True)
        with for_shipment(request.shipment):
            options = finish_with_agent(
                page,
                portal,
                request,
                failed.step,
                model,
                report=lambda text: report("agent", text, True),
            )
        return options, f"{portal.note} {NOTE}".strip()


def _save_shots(data_dir: Path, shipment: str, portal: Portal, page) -> None:  # type: ignore[no-untyped-def]
    """Thay ảnh cũ của web này; không chụp được thì giá vẫn giữ."""
    for old in quote_shots(data_dir, shipment, portal.site):
        old.unlink()
    try:
        shots = portal.screenshots(page)
    except Exception as exc:  # noqa: BLE001 - ảnh chỉ để đối chiếu
        logger.warning("%s: không chụp được trang: %s", portal.site, type(exc).__name__)
        return
    folder = data_dir / "quote_shots" / shipment.upper()
    folder.mkdir(parents=True, exist_ok=True)
    slug = "".join(c for c in portal.site.lower() if c.isascii() and c.isalnum())
    for index, shot in enumerate(shots[:9], 1):
        (folder / f"{slug}-{index}.png").write_bytes(shot)

"""Lấy giá cho một yêu cầu: chạy từng web, lưu giá và ảnh, gom lỗi."""

import logging
import os
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from falcon.agent.quoting.fallback import NOTE, finish_with_agent
from falcon.agent.tracing import for_shipment
from falcon.backend.portals.base import Portal, PortalError, QuoteRequest, StepFailed
from falcon.backend.portals.exfreight import Exfreight
from falcon.backend.portals.myunishippers import MyUnishippers
from falcon.backend.portals.shiprite import ShipRite
from falcon.backend.shipments.quotes import QuoteOption, QuoteRepository, SiteQuotes, quote_shots
from falcon.backend.storage.connection import make_dict_connection

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext

logger = logging.getLogger(__name__)

PORTALS: tuple[Portal, ...] = (MyUnishippers(), Exfreight(), ShipRite())


def run_request(
    context: BrowserContext,
    request: QuoteRequest,
    database_url: str,
    data_dir: Path,
    model: str,
    portals: Sequence[Portal] = PORTALS,
    *,
    minimize: bool = True,
) -> str:
    """Hỏi giá trên mọi web; web lỗi không chặn web khác. Trả chuỗi lỗi (rỗng: đủ cả)."""
    errors = []
    for portal in portals:
        page = context.new_page()
        if minimize:
            _minimize(context, page)
        try:
            options, note = _quote_one(page, portal, request, model)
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
            logger.info("%s %s: %d giá", request.shipment, portal.site, len(options))
        except PortalError as error:
            errors.append(f"{portal.site}: {error}")
        except Exception as exc:  # noqa: BLE001 - không chép thông điệp: có thể chứa bí mật
            errors.append(f"{portal.site}: lỗi {type(exc).__name__}")
        finally:
            page.close()
    for message in errors:
        logger.warning("%s %s", request.shipment, message)
    return "; ".join(errors)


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
    page, portal: Portal, request: QuoteRequest, model: str
) -> tuple[list[QuoteOption], str]:
    try:
        portal.open(page)
        options = portal.quote(page, request)
        if not options:
            raise StepFailed("đọc giá")
        return options, portal.note
    except StepFailed as failed:
        if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
            raise
        logger.warning("%s: %s, gọi agent", portal.site, failed)
        with for_shipment(request.shipment):
            options = finish_with_agent(page, portal, request, failed.step, model)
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

"""Exfreight (Exfresso). Giá đọc từ DOM."""

import re
from typing import TYPE_CHECKING, Any

from falcon.backend.portals.base import (
    LoginFailed,
    Portal,
    QuoteRequest,
    StepFailed,
    number,
    parse_price,
)
from falcon.backend.shipments.quotes import QuoteOption

if TYPE_CHECKING:
    from playwright.sync_api import Page

_ROWS = """() => [...document.querySelectorAll('div')]
  .filter(r => r.children.length === 7 && r.querySelectorAll('time').length === 1)
  .map(r => ({ carrier: r.children[0].querySelector('span').textContent.trim(),
               price: r.children[4].querySelector('div').textContent.trim(),
               days: r.children[3].textContent.trim() }))"""


def parse_rows(rows: list[dict[str, str]]) -> list[QuoteOption]:
    """Đổi các dòng đọc từ trang thành danh sách giá; bỏ mã hãng trong ngoặc ở cuối tên."""
    options = []
    for row in rows:
        days = re.match(r"(\d+)", row["days"])
        options.append(
            QuoteOption(
                carrier=re.sub(r"\s*\([A-Z]{4,6}\)$", "", row["carrier"]),
                price=parse_price(row["price"]),
                transit_days=int(days.group(1)) if days else None,
            )
        )
    return options


class Exfreight(Portal):
    """Exfreight; form không có ô class và xếp chồng."""

    site = "Exfreight"
    url = "https://exfreight.flipstone.com/menu/customer"
    env_prefix = "EXFREIGHT"
    hosts = ("exfreight.flipstone.com",)
    date_format = "%Y-%m-%d"
    note = "Giá của Exfreight tính hàng xếp chồng được; hàng không xếp chồng phải email hỏi riêng."
    login_marker = "input#password"
    form_marker = "a:has-text('Get a Quote')"

    def submit_login(self, page: Page, user: str, password: str) -> None:
        """Form một bước."""
        page.fill("input#username", user)
        page.fill("input#password", password)
        page.get_by_role("button", name="Sign In").click()
        page.wait_for_selector("input#password", state="detached", timeout=45_000)

    def quote(self, page: Page, request: QuoteRequest) -> list[QuoteOption]:
        """Get a Quote → điền → Choose Services → Get Rating."""
        step = self.report("mở form")
        try:
            page.locator(self.form_marker).first.click()
            page.wait_for_selector("#pickup0", timeout=30_000)
            step = self.report("ngày lấy")
            day = page.get_by_placeholder("Ship Day (YYYY-MM-DD)")
            day.fill(request.ship_date.strftime(self.date_format))
            step = self.report("địa chỉ")
            for selector, zip_code in (
                ("#pickup0", request.origin_zip),
                ("#delivery0", request.dest_zip),
            ):
                page.locator(selector).press_sequentially(zip_code, delay=100)
                page.get_by_role("listitem").filter(has_text=zip_code).first.click()
            step = self.report("kiện hàng")
            self._field(page, "Commodity description").fill(request.description)
            self._field(page, "Quantity").fill(str(request.quantity))
            self._field(page, "Length").fill(number(request.length_in))
            self._field(page, "Width").fill(number(request.width_in))
            self._field(page, "Height").fill(number(request.height_in))
            self._field(page, "Combined Wt.").fill(number(request.total_weight_lb))
            step = self.report("lấy giá")
            page.get_by_role("button", name="Choose Services").click()
            page.get_by_role("button", name="Get Rating").click()
            page.wait_for_url(re.compile("select_quote"), timeout=90_000)
            page.wait_for_selector("time", timeout=60_000)
            return parse_rows(self._all_rows(page))
        except StepFailed, LoginFailed:
            raise
        except Exception:  # noqa: BLE001 - lỗi Playwright đổi thành tên bước
            raise StepFailed(step) from None

    def read_results(self, page: Page, payloads: list[Any]) -> list[QuoteOption]:
        """Đọc các dòng giá đang hiện."""
        return parse_rows(self._all_rows(page)) if "select_quote" in page.url else []

    def _all_rows(self, page: Page) -> list[dict[str, str]]:
        """Giá về dần: đọc đến khi số dòng đứng yên 30 giây (tối đa 2 phút)."""
        rows: list[dict[str, str]] = []
        still = 0
        for _ in range(40):
            page.wait_for_timeout(3000)
            latest = page.evaluate(_ROWS)
            still = still + 1 if len(latest) == len(rows) else 0
            rows = latest
            if still >= 10:
                break
        return rows

    def _field(self, page: Page, label: str):  # type: ignore[no-untyped-def]
        return page.locator(f"div[class*=field]:has(> label:text-is('{label}')) input").first

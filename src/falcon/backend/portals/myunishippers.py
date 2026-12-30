"""myUnishippers LTL. Giá đọc từ JSON `/svc/shopFlow` mà trang nhận về."""

from typing import TYPE_CHECKING, Any

from falcon.backend.portals.base import LoginFailed, Portal, QuoteRequest, StepFailed, number
from falcon.backend.shipments.quotes import QuoteOption

if TYPE_CHECKING:
    from playwright.sync_api import Page

_GET_QUOTE = '[id="BOOK_SHIPMENT.BUTTON_LABELS.GET_QUOTES"]'
_HIDE_FOOTER = """() => { for (const e of document.querySelectorAll('body *')) {
  const p = getComputedStyle(e).position;
  if ((p === 'fixed' || p === 'sticky') && /SAVE QUOTE/i.test(e.innerText || ''))
    e.style.visibility = 'hidden'; } }"""


def parse_offers(payload: dict[str, Any]) -> list[QuoteOption]:
    """Đổi phản hồi `shopFlow` thành danh sách giá."""
    options = []
    for offer in payload["response"]["offerList"]:
        transit = offer["offeredProductList"][0]["shopRQShipment"].get("timeInTransit") or {}
        guaranteed = transit.get("serviceLevel") == "GUARANTEED"
        options.append(
            QuoteOption(
                carrier=offer["primaryVendor"]["preferredName"]
                + (" (Guaranteed)" if guaranteed else ""),
                price=str(offer["totalOfferPrice"]["value"]),
                transit_days=transit.get("transitDays"),
            )
        )
    return options


class MyUnishippers(Portal):
    """myUnishippers, đăng nhập Auth0 hai bước."""

    site = "myUnishippers"
    url = "https://www.myunishippers.com/ship/ltl"
    env_prefix = "MYUNISHIPPERS"
    hosts = ("www.myunishippers.com", "auth.myunishippers.com")
    note = "Stackability follows the selected Stackable box."
    login_marker = "input#username"
    form_marker = _GET_QUOTE
    result_api = "/svc/shopFlow"

    def read_results(self, page: Page, payloads: list[Any]) -> list[QuoteOption]:
        """Đọc từ phản hồi `shopFlow` gần nhất."""
        return parse_offers(payloads[-1]) if payloads else []

    def submit_login(self, page: Page, user: str, password: str) -> None:
        """Bước tên đăng nhập rồi bước mật khẩu."""
        page.fill("input#username", user)
        page.click("button[name=action]:visible")
        page.wait_for_selector("input#password", timeout=30_000)
        self.check_host(page)
        page.fill("input#password", password)
        page.click("button[name=action]:visible")
        page.wait_for_url("https://www.myunishippers.com/**", timeout=45_000)

    def quote(self, page: Page, request: QuoteRequest) -> list[QuoteOption]:
        """Điền form, bấm Get Quote."""
        step = self.report("select packaging")
        try:
            self._choose(page, "handlingUnitTypes", request.packaging)
            step = self.report("dimensions")
            self._fill(page, "numUnits", str(request.quantity))
            self._choose(page, "stackable", "Yes" if request.stackable else "No")
            self._fill(page, "length", number(request.length_in))
            self._fill(page, "width", number(request.width_in))
            self._fill(page, "height", number(request.height_in))
            step = self.report("weight and class")
            self._choose(page, "commodityClass", request.freight_class)
            self._fill(page, "weight", number(request.total_weight_lb))
            step = self.report("pickup date")
            self._fill(page, "shippingDate", request.ship_date.strftime(self.date_format))
            step = self.report("addresses")
            page.get_by_text("Clear All", exact=True).first.click()  # không phải thẻ button
            postal = page.locator("mat-form-field", has_text="Postal Code").locator("input")
            for index, zip_code in enumerate((request.origin_zip, request.dest_zip)):
                postal.nth(index).press_sequentially(zip_code, delay=80)
                postal.nth(index).press("Tab")
                page.wait_for_timeout(3000)
                page.keyboard.press("Escape")
                if postal.nth(index).input_value() != zip_code:
                    raise StepFailed("check ZIP")
            step = self.report("get rates")
            with page.expect_response(
                lambda r: "/svc/shopFlow" in r.url, timeout=90_000
            ) as response:
                page.click(_GET_QUOTE)
            return parse_offers(response.value.json())
        except StepFailed, LoginFailed:
            raise
        except Exception:  # noqa: BLE001 - lỗi Playwright đổi thành tên bước
            raise StepFailed(step) from None

    def screenshots(self, page: Page) -> list[bytes]:
        """Mỗi trang kết quả một ảnh, ẩn thanh nút che mất hãng."""
        page.wait_for_selector("text=Items per page", timeout=30_000)
        page.evaluate(_HIDE_FOOTER)
        shots = [page.screenshot(full_page=True)]
        next_page = page.locator(".mat-mdc-paginator-navigation-next")
        while len(shots) < 5 and next_page.is_enabled():
            next_page.click()
            page.wait_for_timeout(1000)
            shots.append(page.screenshot(full_page=True))
        return shots

    def _fill(self, page: Page, name: str, value: str) -> None:
        field = page.locator(f"input[formcontrolname={name}]").first
        field.fill(value)
        field.press("Tab")

    def _choose(self, page: Page, name: str, option: str) -> None:
        # Nhãn nổi (vd "Class") đè lên ô và chặn click, nên mở danh sách bằng bàn phím.
        page.locator(f"mat-select[formcontrolname={name}]").first.press("Enter")
        page.get_by_role("option", name=option, exact=True).click()

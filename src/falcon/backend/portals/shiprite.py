"""ShipRite (CTS). Hãng hiện bằng logo, giá đọc từ DOM."""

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

# Tên file logo (mã SCAC) → tên hãng. Mã lạ thì giữ nguyên mã.
_CARRIERS = {
    "PYLE": "A Duie Pyle",
    "FXFE": "FedEx Freight Priority",
    "FXNL": "FedEx Freight Economy",
    "CNWY": "XPO LTL",
    "EXLA": "Estes",
    "FWRA": "Forward Air",
    "AVRT": "Averitt",
}
_TOKENS = r"""() => { const out = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT);
  let n; while ((n = walker.nextNode())) {
    if (n.tagName === 'IMG' && /carrier/i.test(n.src))
      out.push('IMG ' + n.src.split('/').pop().replace(/_logo|\.\w+$/g, ''));
    else { const t = [...n.childNodes].filter(c => c.nodeType === 3)
        .map(c => c.textContent).join(' ').trim();
      if (/^\$[\d,]+\.\d\d$|^\d+ days?$|^TSA$|^Spot Rate/.test(t)) out.push(t); } }
  return out; }"""


def parse_tokens(tokens: list[str]) -> list[QuoteOption]:
    """Đọc dãy `logo, TSA?, số ngày, line haul, fuel, extra, final` theo thứ tự trên trang.

    Dòng không có logo riêng là bản Guaranteed của hãng ngay trên. Dòng đủ bốn số tiền mới tính.
    """
    options: list[QuoteOption] = []
    carrier, tsa, spot, rows_of_carrier = "", False, False, 0
    days: int | None = None
    prices: list[str] = []
    for token in tokens:
        if token.startswith("IMG "):
            code = token[4:].strip()
            carrier = _CARRIERS.get(code.upper(), code)
            tsa, spot, rows_of_carrier, days, prices = False, False, 0, None, []
        elif token == "TSA":
            tsa = True
        elif token.startswith("Spot Rate"):
            spot = True
        elif match := re.match(r"(\d+) days?$", token):
            days, prices = int(match.group(1)), []
        elif days is not None and token.startswith("$"):
            prices.append(parse_price(token))
            if len(prices) == 4:
                tags = [t for t, on in (("TSA", tsa), ("spot rate", spot)) if on]
                if rows_of_carrier:
                    tags.append("Guaranteed")
                name = f"{carrier} ({', '.join(tags)})" if tags else carrier
                options.append(QuoteOption(carrier=name, price=prices[3], transit_days=days))
                rows_of_carrier += 1
                days, prices = None, []
    # Chữ TSA nằm sau dòng đầu của hãng thì áp cho cả các dòng của hãng đó.
    tsa_names = {o.carrier.split(" (")[0] for o in options if "TSA" in o.carrier}
    for option in options:
        base = option.carrier.split(" (")[0]
        if base in tsa_names and "TSA" not in option.carrier:
            rest = option.carrier[len(base) :].strip(" ()")
            option.carrier = f"{base} (TSA, {rest})" if rest else f"{base} (TSA)"
    return options


class ShipRite(Portal):
    """ShipRite; form không có ô xếp chồng."""

    site = "ShipRite"
    url = "https://ondemand.shiprite.com/quick-quote/new"
    env_prefix = "SHIPRITE"
    hosts = ("ondemand.shiprite.com",)
    note = "The form has no stackable option."
    login_marker = "input[name=password]"
    form_marker = ".productLineRow"

    def submit_login(self, page: Page, user: str, password: str) -> None:
        """Form một bước."""
        page.fill("input[name=loginName]", user)
        page.fill("input[name=password]", password)
        page.get_by_role("button", name="Login").click()
        page.wait_for_selector("input[name=password]", state="detached", timeout=45_000)

    def quote(self, page: Page, request: QuoteRequest) -> list[QuoteOption]:
        """Điền Quick Quote, bấm GET A QUOTE."""
        step = self.report("date and ZIP")
        try:
            top = page.locator("app-quick-quote input:visible, app-quick-quote select:visible")
            top.nth(1).fill(request.ship_date.strftime(self.date_format))
            for index, zip_code in ((2, request.origin_zip), (4, request.dest_zip)):
                top.nth(index).press_sequentially(zip_code, delay=80)
                top.nth(index).press("Tab")
                page.wait_for_timeout(2000)
            step = self.report("packages")
            # Thứ tự cột: Weight, Class, Cube, Handling Unit, Qty, L, W, H, Product.
            row = page.locator(".productLineRow").first.locator("input, select")
            row.nth(0).fill(number(request.total_weight_lb))
            row.nth(1).select_option(label=request.freight_class)
            row.nth(3).select_option(label=request.packaging)
            row.nth(4).fill(str(request.quantity))
            sizes = (request.length_in, request.width_in, request.height_in)
            for index, value in zip((5, 6, 7), sizes, strict=True):
                row.nth(index).fill(number(value))
            row.nth(8).fill(request.description)
            row.nth(8).press("Tab")
            step = self.report("get rates")
            button = page.locator("div.btn-filled:has-text('GET A QUOTE'):not(.inactive)")
            button.last.click()
            page.wait_for_url(re.compile("quick-quote-display"), timeout=90_000)
            page.wait_for_selector("text=/\\$[0-9,]+\\.[0-9]{2}/", timeout=90_000)
            page.wait_for_timeout(8000)
            return parse_tokens(page.evaluate(_TOKENS))
        except StepFailed, LoginFailed:
            raise
        except Exception:  # noqa: BLE001 - lỗi Playwright đổi thành tên bước
            raise StepFailed(step) from None

    def read_results(self, page: Page, payloads: list[Any]) -> list[QuoteOption]:
        """Đọc trang kết quả đang mở."""
        if "quick-quote-display" not in page.url:
            return []
        page.wait_for_timeout(8000)
        return parse_tokens(page.evaluate(_TOKENS))

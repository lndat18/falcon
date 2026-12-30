"""Phần chung của các web báo giá: dữ liệu điền form, lỗi, đăng nhập."""

import os
import re
from collections.abc import Callable
from datetime import date
from typing import TYPE_CHECKING, Any, ClassVar
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from falcon.backend.shipments.quotes import QuoteOption

if TYPE_CHECKING:
    from playwright.sync_api import Page

# Mật độ tối thiểu (lb/ft³) của từng class, từ cao xuống.
_DENSITY_CLASSES = (
    (50.0, "50"),
    (35.0, "55"),
    (30.0, "60"),
    (22.5, "65"),
    (15.0, "70"),
    (12.0, "85"),
    (10.0, "92.5"),
    (8.0, "100"),
    (6.0, "125"),
    (4.0, "175"),
    (2.0, "250"),
    (1.0, "300"),
    (0.0, "400"),
)
FREIGHT_CLASSES = ("50", "55", "60", "65", "70", "77.5", "85", "92.5", "100", "110", "125",
                   "150", "175", "200", "250", "300", "400", "500")  # fmt: skip


def freight_class(length_in: float, width_in: float, height_in: float, weight_lb: float) -> str:
    """Class theo mật độ của một kiện."""
    density = weight_lb / (length_in * width_in * height_in / 1728)
    return next(name for minimum, name in _DENSITY_CLASSES if density >= minimum)


class QuoteRequest(BaseModel):
    """Giá trị điền vào form hỏi giá (một nhóm kiện)."""

    shipment: str
    quantity: int = Field(gt=0)
    packaging: str
    length_in: float = Field(gt=0)
    width_in: float = Field(gt=0)
    height_in: float = Field(gt=0)
    weight_lb: float = Field(gt=0)  # mỗi kiện
    freight_class: str
    description: str
    origin_zip: str
    dest_zip: str
    ship_date: date
    stackable: bool

    @property
    def total_weight_lb(self) -> float:
        """Tổng cân cả nhóm."""
        return self.weight_lb * self.quantity

    def summary(self) -> str:
        """Một dòng mô tả giá trị đã điền."""
        size = "×".join(number(v) for v in (self.length_in, self.width_in, self.height_in))
        return (
            f"{self.quantity} {self.packaging} {size} in, {number(self.total_weight_lb)} lb, "
            f"class {self.freight_class}, ZIP {self.origin_zip} → {self.dest_zip}, "
            f"{'xếp chồng được' if self.stackable else 'không xếp chồng'}, "
            "không hàng nguy hiểm, không dịch vụ thêm"
        )


def number(value: float) -> str:
    """Số để điền form: bỏ `.0` thừa, tối đa hai chữ số lẻ."""
    return f"{value:.2f}".rstrip("0").rstrip(".")


class PortalError(Exception):
    """Lỗi của một web; thông điệp do code viết, không chép nội dung trang hay bí mật."""


class LoginFailed(PortalError):
    """Không đăng nhập được: thiếu tài khoản, sai mật khẩu hoặc web đòi xác minh."""


class StepFailed(PortalError):
    """Code không làm được một bước (web đổi giao diện...); agent có thể làm tiếp."""

    def __init__(self, step: str) -> None:
        """`step`: tên bước bị kẹt."""
        super().__init__(f"kẹt ở bước {step}")
        self.step = step


class Portal:
    """Một web báo giá: đăng nhập, điền form, đọc giá."""

    site: ClassVar[str]
    url: ClassVar[str]  # trang form (hoặc trang dẫn tới form)
    env_prefix: ClassVar[str]
    hosts: ClassVar[tuple[str, ...]]  # chỉ nhập mật khẩu và thao tác trên các host này
    date_format: ClassVar[str] = "%m/%d/%Y"
    note: ClassVar[str] = ""
    # Người chạy gắn vào để ghi tiến trình; mặc định không làm gì.
    listener: Callable[[str, bool], None] | None = None

    def report(self, text: str, *, shot: bool = True) -> str:
        """Báo một bước; `shot=False` ở bước đăng nhập (không chụp tài khoản). Trả lại `text`."""
        if self.listener is not None:
            self.listener(text, shot)
        return text

    def open(self, page: Page) -> None:
        """Mở trang hỏi giá, đăng nhập nếu web đòi."""
        self.report("mở trang", shot=False)
        response = page.goto(self.url)
        if response is not None and response.status == 403:
            raise PortalError("web từ chối trình duyệt (403)")
        if self._wait_for_login_or_form(page):
            self.report("đăng nhập", shot=False)
            self._log_in(page)
            page.goto(self.url)
            if self._wait_for_login_or_form(page):
                raise LoginFailed("đăng nhập không được, kiểm tên và mật khẩu trong .env")

    def _wait_for_login_or_form(self, page: Page) -> bool:
        """Chờ một trong hai trang; trả `True` nếu là trang đăng nhập."""
        try:
            login, form = page.locator(self.login_marker), page.locator(self.form_marker)
            login.or_(form).first.wait_for(timeout=45_000)
            return bool(login.first.is_visible())
        except Exception:  # noqa: BLE001 - lỗi Playwright đổi thành tên bước
            raise StepFailed("mở trang") from None

    login_marker: ClassVar[str]
    result_api: ClassVar[str] = ""  # đường dẫn JSON chứa giá, nếu web có
    form_marker: ClassVar[str]

    def credentials(self) -> tuple[str, str]:
        """Đọc `<PREFIX>_USER/PASSWORD` từ môi trường."""
        names = (f"{self.env_prefix}_USER", f"{self.env_prefix}_PASSWORD")
        user, password = (os.environ.get(name, "") for name in names)
        if not user or not password:
            raise LoginFailed(f"thiếu {' hoặc '.join(names)} trong .env")
        return user, password

    def check_host(self, page: Page) -> None:
        """Chặn việc nhập liệu khi trang đã rời khỏi web này."""
        if urlsplit(page.url).hostname not in self.hosts:
            raise LoginFailed("trang chuyển sang tên miền lạ, dừng")

    def _log_in(self, page: Page) -> None:
        user, password = self.credentials()
        self.check_host(page)
        try:
            self.submit_login(page, user, password)
        except PortalError:
            raise
        except Exception:  # noqa: BLE001 - thông điệp Playwright chứa giá trị đã điền (mật khẩu)
            raise LoginFailed("không đăng nhập được (web đổi hoặc đòi xác minh)") from None

    def submit_login(self, page: Page, user: str, password: str) -> None:
        """Điền và gửi form đăng nhập, chờ rời trang đăng nhập."""
        raise NotImplementedError

    def quote(self, page: Page, request: QuoteRequest) -> list[QuoteOption]:
        """Điền form đang mở, bấm hỏi giá, trả các mức giá."""
        raise NotImplementedError

    def read_results(self, page: Page, payloads: list[Any]) -> list[QuoteOption]:
        """Đọc giá ở trang kết quả (sau khi agent đưa tới); rỗng nếu code không đọc được."""
        return []

    def screenshots(self, page: Page) -> list[bytes]:
        """Ảnh trang kết quả để user đối chiếu."""
        return [page.screenshot(full_page=True)]


def parse_price(text: str) -> str:
    """`$1,241.88` → `1241.88`."""
    match = re.search(r"\$\s*([\d,]+(?:\.\d+)?)", text)
    if match is None:
        raise StepFailed("đọc giá")
    return match.group(1).replace(",", "")

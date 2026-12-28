"""Test web `/unassigned` và `/unassigned/{id}` (`unassigned_spec.md` mục 7, 9;
`weekly_spec.md` mục 2, 6 thay phần gom theo ngày và giới hạn 500)."""

import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from falcon.backend.shipments.models import (
    AttachmentInfo,
    EmailView,
    ShipmentDetail,
    ShipmentSummary,
    StoredAttachment,
    SyncStatus,
    UnassignedList,
    UnassignedSummary,
    WeekStats,
)
from falcon.frontend.app import UNASSIGNED_LIMIT, create_app
from falcon.frontend.formatting import group_emails_by_day

XSS = "<script>alert(1)</script>"


class FakePool:
    @contextmanager
    def connection(self) -> Iterator[None]:
        yield None


def _summary(id_: int, **kw: Any) -> UnassignedSummary:
    base: dict[str, Any] = {
        "id": id_,
        "subject": f"subject {id_}",
        "from_addr": f"u{id_}@x.com",
        "from_name": "",
        "sent_at": datetime(2026, 11, 23, 10, 0, tzinfo=UTC),
        "folders": ["INBOX"],
        "attachment_count": 0,
        "is_read": True,
    }
    return UnassignedSummary(**{**base, **kw})


class FakeRepo:
    items: list[UnassignedSummary] = []
    total: int | None = None
    unread_total: int = 0
    emails: dict[int, EmailView] = {}
    shipment_codes: dict[int, str] = {}
    last_list_args: tuple[str | None, int] | None = None
    marked: list[int] = []
    marked_queries: list[str | None] = []

    def __init__(self, conn: object) -> None:
        pass

    def list_shipments(self, query: str | None = None) -> list[ShipmentSummary]:
        return []

    def week_stats(self, start: datetime, end: datetime) -> WeekStats:
        return WeekStats(new_shipments=0, active_shipments=0, emails=0, unassigned=0)

    def get_sync_status(self) -> SyncStatus | None:
        return None

    def get_shipment_detail(self, code: str) -> ShipmentDetail | None:
        return None

    def get_attachment(self, attachment_id: int) -> StoredAttachment | None:
        return None

    def mark_email_read(self, email_id: int) -> None:
        FakeRepo.marked.append(email_id)

    def mark_unassigned_read(self, query: str | None = None) -> int:
        FakeRepo.marked_queries.append(query)
        return 0

    def count_unassigned_unread(self) -> int:
        return FakeRepo.unread_total

    def list_unassigned(self, query: str | None = None, limit: int = 500) -> UnassignedList:
        FakeRepo.last_list_args = (query, limit)
        total = FakeRepo.total if FakeRepo.total is not None else len(FakeRepo.items)
        return UnassignedList(
            items=FakeRepo.items[:limit], total=total, unread_total=FakeRepo.unread_total
        )

    def get_unassigned_email(self, email_id: int) -> EmailView | None:
        return FakeRepo.emails.get(email_id)

    def get_email_shipment_code(self, email_id: int) -> str | None:
        return FakeRepo.shipment_codes.get(email_id)


def _view(id_: int = 7, **kw: Any) -> EmailView:
    base: dict[str, Any] = {
        "id": id_,
        "subject": "Quote please",
        "from_addr": "ann@x.com",
        "from_name": "Ann",
        "to_addrs": ["b@x.com"],
        "cc_addrs": ["c@x.com"],
        "sent_at": None,
        "body_text": "plain body",
        "attachments": [
            AttachmentInfo(id=5, filename="r.pdf", content_type="application/pdf", size_bytes=3)
        ],
        "is_read": False,
    }
    return EmailView(**{**base, **kw})


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> TestClient:
    monkeypatch.setattr("falcon.frontend.app.ShipmentRepository", FakeRepo)
    FakeRepo.items = []
    FakeRepo.total = None
    FakeRepo.unread_total = 0
    FakeRepo.emails = {}
    FakeRepo.shipment_codes = {}
    FakeRepo.last_list_args = None
    FakeRepo.marked = []
    FakeRepo.marked_queries = []
    return TestClient(create_app(cast("Any", FakePool()), tmp_path))


def test_list_renders_rows_newest_as_given(client: TestClient) -> None:
    """Mục 7: mỗi hàng một mail, link tới `/unassigned/{id}`, đúng thứ tự repo trả về."""
    FakeRepo.items = [_summary(3), _summary(2), _summary(1)]

    resp = client.get("/unassigned")

    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    assert re.findall(r'href="/unassigned/(\d+)"', resp.text) == ["3", "2", "1"]


def test_list_columns_content(client: TestClient) -> None:
    """Mục 7: người gửi (tên, không có thì địa chỉ), subject, folder nối ', ', số file."""
    FakeRepo.items = [
        _summary(
            1,
            from_name="Ann Lee",
            subject="Hello there",
            folders=["AE", "INBOX"],
            attachment_count=4,
        ),
        _summary(2, from_name="", from_addr="bare@x.com", subject="Other"),
    ]

    text = client.get("/unassigned").text

    assert "Ann Lee" in text
    assert "bare@x.com" in text
    assert "Hello there" in text
    assert "AE, INBOX" in text


def test_list_escapes_html(client: TestClient) -> None:
    """Mục 7: nội dung được escape."""
    FakeRepo.items = [_summary(1, subject=XSS, from_name=XSS)]

    text = client.get("/unassigned").text

    assert XSS not in text
    assert "&lt;script&gt;" in text


def test_list_marks_unread_rows(client: TestClient) -> None:
    """Mục 7: hàng chưa đọc được đánh dấu, hàng đã đọc thì không."""
    FakeRepo.items = [_summary(1, is_read=False)]
    unread = client.get("/unassigned").text
    FakeRepo.items = [_summary(1, is_read=True)]
    read = client.get("/unassigned").text

    assert "unread" in unread.split("<tbody")[1]
    assert "unread" not in read.split("<tbody")[1]


def test_list_passes_query_and_default_limit(client: TestClient) -> None:
    """Mục 7 + `weekly_spec.md` mục 3: `?q=` chuyển cho repo, limit 5000."""
    client.get("/unassigned", params={"q": "abc"})

    assert UNASSIGNED_LIMIT == 5000
    assert FakeRepo.last_list_args == ("abc", 5000)


def test_list_shows_truncation_notice(client: TestClient) -> None:
    """`weekly_spec.md` mục 6: tổng vượt giới hạn thì hiện "Showing newest 5000 of N"."""
    FakeRepo.items = [_summary(1)]
    FakeRepo.total = 6000

    assert "Showing newest 5000 of 6000" in client.get("/unassigned").text


def test_list_no_truncation_notice_when_under_limit(client: TestClient) -> None:
    """Mục 7: không vượt thì không có dòng cắt."""
    FakeRepo.items = [_summary(1)]

    assert "Showing newest" not in client.get("/unassigned").text


def test_list_empty_is_ok(client: TestClient) -> None:
    """Mục 7: không có mail rời vẫn 200."""
    assert client.get("/unassigned").status_code == 200


def test_sidebar_shows_unread_badge_when_positive(client: TestClient) -> None:
    """Mục 7: sidebar có mục Unassigned kèm số chưa đọc nếu > 0."""
    FakeRepo.unread_total = 7

    page = client.get("/unassigned").text

    assert re.search(r'href="/unassigned"[^>]*>.*?>\s*7\s*<', page, re.DOTALL)


def test_sidebar_has_unassigned_link_without_badge_when_zero(client: TestClient) -> None:
    """Mục 7: không có huy hiệu khi 0."""
    page = client.get("/unassigned").text

    assert 'href="/unassigned"' in page
    nav = page.split('href="/unassigned"')[1].split("</li>")[0]
    assert "unread-badge" not in nav


def test_other_pages_do_not_count_unassigned(client: TestClient) -> None:
    """Mục 7: `/` và `/api/shipment-codes` không tính mail rời."""
    FakeRepo.items = [_summary(1)]

    assert client.get("/api/shipment-codes").json() == []
    assert "subject 1" not in client.get("/").text


def test_detail_ok_and_escaped(client: TestClient) -> None:
    """Mục 7: 200, header/body/file đính kèm hiển thị, escape."""
    FakeRepo.emails = {7: _view(7, subject=XSS, body_text=f"body {XSS}")}

    resp = client.get("/unassigned/7")

    assert resp.status_code == 200
    assert XSS not in resp.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in resp.text
    assert 'href="/view/5"' in resp.text
    assert 'href="/attachments/5"' in resp.text
    assert "ann@x.com" in resp.text and "b@x.com" in resp.text and "c@x.com" in resp.text


def test_detail_html_uses_sandboxed_iframe(client: TestClient) -> None:
    """Mục 7: `iframe srcdoc` sandbox, không cho script."""
    FakeRepo.emails = {7: _view(7, body_html="<p>hi</p>")}

    page = client.get("/unassigned/7").text

    sandbox = re.search(r'sandbox="([^"]*)"', page)
    assert sandbox is not None
    assert "allow-scripts" not in sandbox[1]
    assert "data-srcdoc=" in page


def test_detail_has_only_this_mail_and_read_hook(client: TestClient) -> None:
    """Mục 7: chỉ một mail; trang có cơ chế đánh dấu đã đọc qua `/emails/{id}/read`."""
    FakeRepo.emails = {7: _view(7)}

    page = client.get("/unassigned/7").text

    assert page.count('data-email-id="') == 1
    assert 'data-email-id="7"' in page
    assert "/read" in page and "/emails/" in page


def test_detail_unknown_is_404(client: TestClient) -> None:
    """Mục 7: email_id không tồn tại -> 404."""
    assert client.get("/unassigned/999").status_code == 404


def test_detail_redirects_when_mail_belongs_to_shipment(client: TestClient) -> None:
    """Mục 7/9: mail đã thuộc shipment -> 303 tới `/shipments/{code}`."""
    FakeRepo.shipment_codes = {8: "AE-49270"}

    resp = client.get("/unassigned/8", follow_redirects=False)

    assert resp.status_code == 303
    assert resp.headers["location"] == "/shipments/AE-49270"


def test_detail_non_integer_id_is_422_or_404(client: TestClient) -> None:
    """Biên: id không phải số không được trả 200/500."""
    assert client.get("/unassigned/abc").status_code in (404, 422)


def test_mark_read_route_still_works(client: TestClient) -> None:
    """Mục 7: `POST /emails/{id}/read` có sẵn vẫn dùng được cho mail rời."""
    assert client.post("/emails/7/read").status_code == 204
    assert FakeRepo.marked == [7]


# --- Bổ sung: nút "Mark all as read" ---


class _MarkAllForm(HTMLParser):
    """Thu thuộc tính và chữ của `<form id="mark-all">`."""

    def __init__(self) -> None:
        super().__init__()
        self.forms: list[dict[str, str | None]] = []
        self.text = ""
        self._inside = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "form" and dict(attrs).get("id") == "mark-all":
            self.forms.append(dict(attrs))
            self._inside = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._inside = False

    def handle_data(self, data: str) -> None:
        if self._inside:
            self.text += data


def _mark_all_form(page: str) -> tuple[dict[str, str | None], str]:
    parser = _MarkAllForm()
    parser.feed(page)
    assert len(parser.forms) == 1
    return parser.forms[0], " ".join(parser.text.split())


def test_mark_all_form_without_filter(client: TestClient) -> None:
    """Bổ sung Mark all: form post, nhãn `Mark all as read`, ở đầu trang, hiện khi còn chưa đọc."""
    FakeRepo.items = [_summary(1, is_read=False)]
    FakeRepo.unread_total = 1

    page = client.get("/unassigned").text
    form, text = _mark_all_form(page)

    assert (form.get("method") or "").lower() == "post"
    assert form.get("action") == "/unassigned/read"
    assert "hidden" not in form
    assert text == "Mark all as read"
    assert page.index('id="mark-all"') < page.index("<tbody")


def test_mark_all_form_with_filter_carries_query(client: TestClient) -> None:
    """Bổ sung Mark all: đang lọc thì nhãn `Mark matching as read`, `action` mang `q` mã hóa."""
    FakeRepo.unread_total = 2
    query = "a b&c=d#e"

    form, text = _mark_all_form(client.get("/unassigned", params={"q": query}).text)

    action = urlsplit(form.get("action") or "")
    assert action.path == "/unassigned/read"
    assert parse_qs(action.query) == {"q": [query]}
    assert action.fragment == ""
    assert text == "Mark matching as read"


def test_mark_all_form_hidden_when_nothing_unread(client: TestClient) -> None:
    """Bổ sung Mark all: `unread_total` bằng 0 thì form có thuộc tính `hidden`."""
    FakeRepo.items = [_summary(1, is_read=True)]

    form, _ = _mark_all_form(client.get("/unassigned").text)

    assert "hidden" in form


def test_mark_all_post_without_query(client: TestClient) -> None:
    """Bổ sung Mark all: POST không `q` -> đánh dấu tất cả, 303 về `/unassigned`."""
    resp = client.post("/unassigned/read", follow_redirects=False)

    assert resp.status_code == 303
    assert resp.headers["location"] == "/unassigned"
    assert FakeRepo.marked_queries in ([None], [""])


def test_mark_all_post_empty_query_is_not_kept(client: TestClient) -> None:
    """Bổ sung Mark all: `q` rỗng không được giữ trên URL redirect."""
    resp = client.post("/unassigned/read?q=", follow_redirects=False)

    assert resp.status_code == 303
    assert resp.headers["location"] == "/unassigned"
    assert FakeRepo.marked_queries in ([None], [""])


def test_mark_all_post_keeps_encoded_query(client: TestClient) -> None:
    """Bổ sung Mark all: gọi repo với `q`; redirect giữ `q` đã mã hóa URL."""
    query = "a b&c=d#é"

    resp = client.post("/unassigned/read", params={"q": query}, follow_redirects=False)

    assert resp.status_code == 303
    location = resp.headers["location"]
    assert location.isascii() and " " not in location and "#" not in location
    assert urlsplit(location).path == "/unassigned"
    assert parse_qs(urlsplit(location).query) == {"q": [query]}
    assert FakeRepo.marked_queries == [query]


def test_mark_all_post_query_of_64_chars_is_accepted(client: TestClient) -> None:
    """Bổ sung Mark all: `q` tối đa 64 ký tự vẫn hợp lệ."""
    resp = client.post("/unassigned/read", params={"q": "x" * 64}, follow_redirects=False)

    assert resp.status_code == 303
    assert FakeRepo.marked_queries == ["x" * 64]


def test_mark_all_post_query_over_64_chars_is_rejected(client: TestClient) -> None:
    """Bổ sung Mark all: `q` dài hơn 64 ký tự bị từ chối, không đánh dấu gì."""
    resp = client.post("/unassigned/read", params={"q": "x" * 65}, follow_redirects=False)

    assert resp.status_code in (400, 422)
    assert FakeRepo.marked_queries == []


# --- nhóm theo tuần (`weekly_spec.md` mục 2, 6) ---


def _local_noon(day: date) -> datetime:
    """12:00 giờ local của `day`: cùng một ngày local trên mọi múi giờ của máy."""
    return datetime(day.year, day.month, day.day, 12).astimezone()


@pytest.fixture
def vietnam_tz(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Cố định giờ local UTC+7 để kiểm tra việc đổi ngày từ UTC sang giờ local."""
    with monkeypatch.context() as patch:
        patch.setenv("TZ", "Asia/Ho_Chi_Minh")
        time.tzset()
        yield
    time.tzset()


class _DayTable(HTMLParser):
    """Thu các `<tbody class="day">`: từng hàng gồm link mail và các nút của hàng."""

    def __init__(self) -> None:
        super().__init__()
        self.days: list[list[dict[str, Any]]] = []
        self.links_outside_days: list[int] = []
        self._in_day = False
        self._button: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "tbody" and "day" in (values.get("class") or "").split():
            self.days.append([])
            self._in_day = True
        elif tag == "tr" and self._in_day:
            self.days[-1].append({"ids": [], "buttons": []})
        elif tag == "button" and self._in_day and self.days[-1]:
            self._button = {**values, "text": ""}
            self.days[-1][-1]["buttons"].append(self._button)
        elif tag == "a":
            match = re.fullmatch(r"/unassigned/(\d+)", values.get("href") or "")
            if match is None:
                return
            if self._in_day and self.days[-1]:
                self.days[-1][-1]["ids"].append(int(match[1]))
            else:
                self.links_outside_days.append(int(match[1]))

    def handle_endtag(self, tag: str) -> None:
        if tag == "tbody":
            self._in_day = False
        elif tag == "button":
            self._button = None

    def handle_data(self, data: str) -> None:
        if self._button is not None:
            self._button["text"] += data


def _day_table(page: str) -> _DayTable:
    parser = _DayTable()
    parser.feed(page)
    return parser


def _label(day: list[dict[str, Any]]) -> str:
    """Nhãn trên nút ở hàng đầu của nhóm."""
    buttons = day[0]["buttons"]
    assert len(buttons) == 1
    return " ".join(buttons[0]["text"].split())


def _ids(day: list[dict[str, Any]]) -> list[int]:
    return [i for row in day for i in row["ids"]]


def test_group_by_day_accepts_unassigned_summary() -> None:
    """Bổ sung nhóm theo ngày, Interface: nhận `UnassignedSummary`, nhãn và thứ tự không đổi."""
    today = date(2026, 12, 21)
    items = [
        _summary(6, sent_at=_local_noon(today)),
        _summary(5, sent_at=_local_noon(today)),
        _summary(4, sent_at=_local_noon(today)),
        _summary(3, sent_at=_local_noon(date(2026, 12, 20))),
        _summary(2, sent_at=_local_noon(date(2026, 12, 19))),
        _summary(1, sent_at=None),
    ]

    groups = group_emails_by_day(items, today)

    assert [g.label for g in groups] == [
        "Today (3 messages)",
        "Yesterday (1 message)",
        "19/12/2026 (1 message)",
        "No date (1 message)",
    ]
    assert [[e.id for e in g.emails] for g in groups] == [[6, 5, 4], [3], [2], [1]]


def _week_items() -> list[UnassignedSummary]:
    """Hai tuần cũ cố định và một mail thiếu ngày."""
    return [
        _summary(4, sent_at=_local_noon(date(2020, 3, 8))),  # Chủ nhật
        _summary(3, sent_at=_local_noon(date(2020, 3, 2))),  # thứ Hai cùng tuần
        _summary(2, sent_at=_local_noon(date(2020, 3, 1))),
        _summary(1, sent_at=None),
    ]


def test_list_groups_rows_by_week(client: TestClient) -> None:
    """Mục 2, 6: mỗi tuần một `tbody.day`, giữ thứ tự, mọi mail nằm trong nhóm."""
    FakeRepo.items = _week_items()

    table = _day_table(client.get("/unassigned").text)

    assert [_label(d) for d in table.days] == [
        "Week 02/03/2020 – 08/03/2020 (2 emails)",
        "Week 24/02/2020 – 01/03/2020 (1 email)",
        "No date (1 email)",
    ]
    assert [_ids(d) for d in table.days] == [[4, 3], [2], [1]]
    assert table.links_outside_days == []


def test_list_week_header_is_toggle_button_first_open(client: TestClient) -> None:
    """Mục 2: nút `type="button"`; không có tuần gần đây thì chỉ mở nhóm đầu."""
    FakeRepo.items = _week_items()

    days = _day_table(client.get("/unassigned").text).days

    expanded = []
    for day in days:
        assert day[0]["ids"] == []
        [button] = day[0]["buttons"]
        assert button.get("type") == "button"
        expanded.append(button.get("aria-expanded"))
    assert expanded == ["true", "false", "false"]


def test_list_with_query_opens_every_week(client: TestClient) -> None:
    """Mục 2: đang lọc bằng `q` thì mở hết."""
    FakeRepo.items = _week_items()

    days = _day_table(client.get("/unassigned", params={"q": "subject"}).text).days

    assert [d[0]["buttons"][0].get("aria-expanded") for d in days] == ["true"] * 3


def test_list_labels_this_week_and_last_week(client: TestClient) -> None:
    """Mục 2: nhãn This week/Last week theo ngày local hiện tại, cả hai mở sẵn."""
    while True:
        today = date.today()
        monday = today - timedelta(days=today.weekday())
        FakeRepo.items = [
            _summary(3, sent_at=_local_noon(today)),
            _summary(2, sent_at=_local_noon(monday - timedelta(days=1))),
            _summary(1, sent_at=_local_noon(date(2020, 3, 5))),
        ]
        page = client.get("/unassigned").text
        if date.today() == today:  # chạy lại nếu vừa qua nửa đêm
            break

    last = monday - timedelta(days=7)
    days = _day_table(page).days
    assert [_label(d) for d in days] == [
        f"This week · {monday:%d/%m} – {monday + timedelta(days=6):%d/%m} (1 email)",
        f"Last week · {last:%d/%m} – {last + timedelta(days=6):%d/%m} (1 email)",
        "Week 02/03/2020 – 08/03/2020 (1 email)",
    ]
    assert [d[0]["buttons"][0].get("aria-expanded") for d in days] == ["true", "true", "false"]


def test_list_groups_by_local_week(client: TestClient, vietnam_tz: None) -> None:
    """Mục 2: tuần tính theo giờ local, không theo UTC."""
    FakeRepo.items = [
        _summary(2, sent_at=datetime(2020, 3, 1, 20, 0, tzinfo=UTC)),  # thứ Hai 02/03 giờ local
        _summary(1, sent_at=datetime(2020, 3, 1, 10, 0, tzinfo=UTC)),  # Chủ nhật 01/03
    ]

    days = _day_table(client.get("/unassigned").text).days

    assert [_label(d) for d in days] == [
        "Week 02/03/2020 – 08/03/2020 (1 email)",
        "Week 24/02/2020 – 01/03/2020 (1 email)",
    ]


def test_list_truncated_marks_last_group_with_plus(client: TestClient) -> None:
    """Mục 6: tổng vượt giới hạn thì tuần cuối ghi `(2+ emails)`."""
    FakeRepo.items = [
        _summary(4, sent_at=_local_noon(date(2020, 3, 5))),
        _summary(3, sent_at=_local_noon(date(2020, 3, 5))),
        _summary(2, sent_at=_local_noon(date(2020, 2, 27))),
        _summary(1, sent_at=_local_noon(date(2020, 2, 27))),
    ]
    FakeRepo.total = 6000

    days = _day_table(client.get("/unassigned").text).days

    assert [_label(d) for d in days] == [
        "Week 02/03/2020 – 08/03/2020 (2 emails)",
        "Week 24/02/2020 – 01/03/2020 (2+ emails)",
    ]


def test_list_not_truncated_has_no_plus(client: TestClient) -> None:
    """Mục 6: `total` bằng số dòng hiển thị thì không có dấu `+`."""
    FakeRepo.items = [
        _summary(2, sent_at=_local_noon(date(2020, 3, 4))),
        _summary(1, sent_at=_local_noon(date(2020, 3, 4))),
    ]
    FakeRepo.total = 2

    days = _day_table(client.get("/unassigned").text).days

    assert [_label(d) for d in days] == ["Week 02/03/2020 – 08/03/2020 (2 emails)"]


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({}, "No emails without a shipment code."),
        ({"q": "zzz"}, "No matching emails."),
    ],
)
def test_list_empty_has_message_and_no_groups(
    client: TestClient, params: dict[str, str], message: str
) -> None:
    """Bổ sung nhóm theo ngày: danh sách rỗng giữ thông báo cũ, không có nhóm."""
    page = client.get("/unassigned", params=params).text

    assert message in page
    assert _day_table(page).days == []


# --- lọc theo loại (`weekly_spec.md` mục 4, 6) ---


class _KindPage(HTMLParser):
    """Thu các link `channel-btn`, form lọc và link `Clear filter`."""

    def __init__(self) -> None:
        super().__init__()
        self.buttons: list[dict[str, Any]] = []
        self.links: list[dict[str, Any]] = []
        self.search_inputs: dict[str, str] = {}
        self._link: dict[str, Any] | None = None
        self._in_search = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "a":
            self._link = {**values, "text": ""}
            self.links.append(self._link)
            if "channel-btn" in (values.get("class") or "").split():
                self.buttons.append(self._link)
        elif tag == "form" and "search" in (values.get("class") or "").split():
            self._in_search = True
        elif tag == "input" and self._in_search and values.get("name"):
            self.search_inputs[values["name"] or ""] = values.get("value") or ""

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._link = None
        elif tag == "form":
            self._in_search = False

    def handle_data(self, data: str) -> None:
        if self._link is not None:
            self._link["text"] += data


def _kind_page(page: str) -> _KindPage:
    parser = _KindPage()
    parser.feed(page)
    return parser


def _button_counts(page: str) -> list[tuple[str, int]]:
    result = []
    for button in _kind_page(page).buttons:
        match = re.fullmatch(r"(.*?)\s*\(?(\d+)\)?", " ".join(button["text"].split()))
        assert match is not None, button["text"]
        result.append((match[1], int(match[2])))
    return result


def _params(href: str) -> dict[str, list[str]]:
    assert urlsplit(href).path == "/unassigned"
    return parse_qs(urlsplit(href).query)


def _current(page: str) -> list[str]:
    return [
        " ".join(b["text"].split()).rstrip("()0123456789 ")
        for b in _kind_page(page).buttons
        if b.get("aria-current") == "true"
    ]


_SUBJECTS = {
    7: "hello",
    6: "Automatic reply: hi",
    5: "Your verification code",
    4: "Invoice 12",
    3: "Status message",
    2: "999-12345678",
    1: "999 87654321",
}


def _all_kinds() -> list[UnassignedSummary]:
    return [
        _summary(i, subject=s, sent_at=_local_noon(date(2020, 3, 5))) for i, s in _SUBJECTS.items()
    ]


def test_kind_buttons_order_and_counts(client: TestClient) -> None:
    """Mục 4, 6: nút theo thứ tự cố định, kèm số email đã nạp; All đang chọn."""
    FakeRepo.items = _all_kinds()

    page = client.get("/unassigned").text

    assert _button_counts(page) == [
        ("All", 7),
        ("MAWB", 2),
        ("Trucking", 1),
        ("Invoice", 1),
        ("Verification code", 1),
        ("Out of office", 1),
        ("Other", 1),
    ]
    assert _current(page) == ["All"]


def test_kind_with_no_email_is_not_shown(client: TestClient) -> None:
    """Mục 6: loại 0 email thì không hiện."""
    FakeRepo.items = [_summary(2, subject="Invoice 1"), _summary(1, subject="Invoice 2")]

    assert _button_counts(client.get("/unassigned").text) == [("All", 2), ("Invoice", 2)]


def test_selected_kind_with_no_email_is_shown(client: TestClient) -> None:
    """Mục 6: loại đang chọn vẫn hiện dù 0 email."""
    FakeRepo.items = [_summary(1, subject="Invoice 1")]

    page = client.get("/unassigned", params={"kind": "mawb"}).text

    assert _button_counts(page) == [("All", 1), ("MAWB", 0), ("Invoice", 1)]
    assert _current(page) == ["MAWB"]
    assert _day_table(page).days == []


@pytest.mark.parametrize(
    ("kind", "ids"),
    [
        ("mawb", [2, 1]),
        ("trucking", [3]),
        ("invoice", [4]),
        ("verification", [5]),
        ("out_of_office", [6]),
        ("other", [7]),
        ("", [7, 6, 5, 4, 3, 2, 1]),
    ],
)
def test_kind_filters_rows(client: TestClient, kind: str, ids: list[int]) -> None:
    """Mục 6: `kind` lọc hàng và số đếm của tuần; `kind` rỗng là tất cả; mở hết."""
    FakeRepo.items = _all_kinds()

    resp = client.get("/unassigned", params={"kind": kind})

    assert resp.status_code == 200
    [day] = _day_table(resp.text).days
    assert _ids(day) == ids
    assert _label(day).endswith(f"({len(ids)} email{'' if len(ids) == 1 else 's'})")
    assert FakeRepo.last_list_args is not None
    assert FakeRepo.last_list_args[1] == 5000


def test_kind_keeps_all_counts_and_marks_current(client: TestClient) -> None:
    """Mục 6: chọn một loại không đổi số trên các nút."""
    FakeRepo.items = _all_kinds()
    everything = _button_counts(client.get("/unassigned").text)

    page = client.get("/unassigned", params={"kind": "invoice"}).text

    assert _button_counts(page) == everything
    assert _current(page) == ["Invoice"]


def test_kind_opens_every_week(client: TestClient) -> None:
    """Mục 2: đang lọc bằng `kind` thì mở hết."""
    FakeRepo.items = [
        _summary(2, subject="Invoice", sent_at=_local_noon(date(2020, 3, 12))),
        _summary(1, subject="Invoice", sent_at=_local_noon(date(2020, 3, 5))),
    ]

    days = _day_table(client.get("/unassigned", params={"kind": "invoice"}).text).days

    assert [d[0]["buttons"][0].get("aria-expanded") for d in days] == ["true", "true"]


@pytest.mark.parametrize("kind", ["bogus", "MAWB "])
def test_unknown_kind_is_422(client: TestClient, kind: str) -> None:
    """Mục 6: giá trị lạ trả 422."""
    assert client.get("/unassigned", params={"kind": kind}).status_code == 422


@pytest.mark.parametrize("params", [{}, {"kind": "invoice"}])
def test_kind_buttons_keep_query(client: TestClient, params: dict[str, str]) -> None:
    """Mục 6: link nút giữ `q` (mã hóa URL); nút All không có `kind`."""
    FakeRepo.items = _all_kinds()
    query = "a b&c=d#é"

    page = client.get("/unassigned", params={"q": query, **params}).text

    hrefs = [_params(b.get("href") or "") for b in _kind_page(page).buttons]
    kinds = ["mawb", "trucking", "invoice", "verification", "out_of_office", "other"]
    assert hrefs == [{"q": [query]}, *({"q": [query], "kind": [k]} for k in kinds)]


def test_filter_form_keeps_selected_kind(client: TestClient) -> None:
    """Mục 6: form lọc giữ `kind` đang chọn."""
    page = client.get("/unassigned", params={"kind": "mawb"}).text

    assert _kind_page(page).search_inputs["kind"] == "mawb"


@pytest.mark.parametrize(
    ("params", "expected"),
    [({"q": "x"}, {}), ({"q": "x", "kind": "mawb"}, {"kind": ["mawb"]})],
)
def test_clear_filter_drops_query_keeps_kind(
    client: TestClient, params: dict[str, str], expected: dict[str, list[str]]
) -> None:
    """Mục 6: `Clear filter` bỏ `q`, giữ `kind`."""
    page = client.get("/unassigned", params=params).text

    [link] = [a for a in _kind_page(page).links if a["text"].strip() == "Clear filter"]
    assert _params(link.get("href") or "") == expected


def test_kind_count_line(client: TestClient) -> None:
    """Mục 6: có `kind` thì dòng đếm là `N of M emails without a shipment code`."""
    FakeRepo.items = _all_kinds()

    filtered = client.get("/unassigned", params={"kind": "mawb"}).text
    everything = client.get("/unassigned").text

    assert "2 of 7 emails without a shipment code" in " ".join(filtered.split())
    assert "7 emails without a shipment code" in " ".join(everything.split())
    assert "of 7 emails" not in " ".join(everything.split())


def test_kind_hides_mark_all(client: TestClient) -> None:
    """Mục 6: có `kind` thì ẩn nút đánh dấu đã đọc."""
    FakeRepo.items = [_summary(1, subject="Invoice", is_read=False)]
    FakeRepo.unread_total = 1

    page = client.get("/unassigned", params={"kind": "invoice"}).text

    parser = _MarkAllForm()
    parser.feed(page)
    assert all("hidden" in form for form in parser.forms)

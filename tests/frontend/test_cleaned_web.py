"""Test mục "Cleaned version" trên trang shipment (`cleaning_spec.md` mục 10), dữ liệu bịa."""

import html
import logging
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from falcon.backend.shipments.models import EmailView, ShipmentDetail
from falcon.backend.shipments.parties import Channel, PartyDirectory
from falcon.frontend.app import create_app

CODE = "AE-100"
CONN = object()
DETAILS = re.compile(r'<details class="cleaned"([^>]*)>(.*?)</details>', re.DOTALL)
PANE = re.compile(r'<article class="pane" data-email-id="(\d+)"[^>]*>(.*?)</article>', re.DOTALL)

Cleaned = Callable[[Any, list[EmailView]], Mapping[int, str]]


class FakePool:
    @contextmanager
    def connection(self) -> Iterator[object]:
        yield CONN


def _email(id_: int, body_html: str = "") -> EmailView:
    return EmailView(
        id=id_,
        subject=f"subject {id_}",
        from_addr="a@x.example",
        to_addrs=["b@y.example"],
        cc_addrs=[],
        sent_at=None,
        body_text=f"raw body {id_}",
        body_html=body_html,
        attachments=[],
    )


class FakeShipments:
    """Email 1 thân text, email 2 thân HTML (hai kiểu khung đọc)."""

    def __init__(self, conn: object) -> None:
        pass

    def get_shipment_detail(self, code: str) -> ShipmentDetail | None:
        return ShipmentDetail(code=CODE, emails=[_email(2, "<p>html body</p>"), _email(1)])

    def get_sync_status(self) -> None:
        return None

    def count_unassigned_unread(self) -> int:
        return 0


class FakeGold:
    def __init__(self, conn: object) -> None:
        pass

    def get_labels(self, code: str) -> dict[int, Channel]:
        return {}

    def is_holdout(self, code: str) -> bool:
        return False


class NoAiGroups:
    def __init__(self, conn: object) -> None:
        pass

    def get_for_shipment(self, code: str) -> dict[int, Any]:
        return {}


@pytest.fixture(autouse=True)
def _wire(monkeypatch: pytest.MonkeyPatch) -> None:
    directory = PartyDirectory(domains={"x.example": Channel.AGENCY})
    monkeypatch.setattr("falcon.frontend.app.ShipmentRepository", FakeShipments)
    monkeypatch.setattr("falcon.frontend.app.GoldRepository", FakeGold)
    monkeypatch.setattr("falcon.frontend.app.AiGroupRepository", NoAiGroups)
    monkeypatch.setattr("falcon.frontend.app.load_party_directory", lambda *a, **k: directory)


def _page(tmp_path: Path, cleaned_texts: Cleaned | None) -> str:
    app = create_app(cast("Any", FakePool()), tmp_path, cleaned_texts=cleaned_texts)
    response = TestClient(app).get(f"/shipments/{CODE}")
    assert response.status_code == 200
    return response.text


def _panes(page: str) -> dict[int, str]:
    return {int(email_id): inner for email_id, inner in PANE.findall(page)}


def _pre_text(details_inner: str) -> str:
    match = re.search(r"<pre[^>]*>(.*?)</pre>", details_inner, re.DOTALL)
    assert match is not None
    return html.unescape(match.group(1))


def test_each_pane_shows_its_cleaned_text_mục_10(tmp_path: Path) -> None:
    """Mục 10: mỗi khung đọc có đúng khối của email đó (khóa email_id), mặc định đóng."""
    texts = {1: "CLEANED-ONE\nsecond line", 2: "CLEANED-TWO"}
    panes = _panes(_page(tmp_path, lambda conn, emails: texts))

    for email_id, expected in texts.items():
        found = DETAILS.findall(panes[email_id])
        assert len(found) == 1
        attributes, inner = found[0]
        assert not re.search(r"\bopen\b", attributes)
        assert re.search(r"<summary[^>]*>\s*Cleaned version\s*</summary>", inner)
        assert _pre_text(inner) == expected


@pytest.mark.parametrize(
    ("email_id", "body_tag"), [(1, '<pre class="body"'), (2, '<iframe class="body-html"')]
)
def test_section_is_right_before_body_mục_10(tmp_path: Path, email_id: int, body_tag: str) -> None:
    """Mục 10: ngay trước thân thư (cả thân text lẫn HTML)."""
    pane = _panes(_page(tmp_path, lambda conn, emails: {1: "one", 2: "two"}))[email_id]
    match = DETAILS.search(pane)
    assert match is not None
    assert pane[match.end() :].lstrip().startswith(body_tag)


def test_content_is_escaped_mục_10(tmp_path: Path) -> None:
    """Mục 10: nội dung escape như văn bản thường."""
    text = (
        '<email n="1">\nAlex <alex@x.example> & "co"\n<script>alert("cleaned")</script>\n</email>'
    )
    page = _page(tmp_path, lambda conn, emails: {1: text})

    assert '<script>alert("cleaned")</script>' not in page
    match = DETAILS.search(_panes(page)[1])
    assert match is not None
    assert "<email" not in match.group(2)
    assert _pre_text(match.group(2)) == text


def test_function_receives_connection_and_shipment_emails_mục_10(tmp_path: Path) -> None:
    """Mục 10: chữ ký `(conn, emails)`."""
    calls: list[tuple[Any, list[int]]] = []

    def cleaned(conn: Any, emails: list[EmailView]) -> Mapping[int, str]:
        calls.append((conn, sorted(e.id for e in emails)))
        return {}

    _page(tmp_path, cleaned)

    assert calls == [(CONN, [1, 2])]


def test_no_function_no_section_mục_10(tmp_path: Path) -> None:
    """Mục 10: `cleaned_texts=None` thì trang như cũ."""
    page = _page(tmp_path, None)

    assert DETAILS.search(page) is None
    assert all("Cleaned version" not in pane for pane in _panes(page).values())
    assert "raw body 1" in page


def test_email_without_key_has_no_section_mục_10(tmp_path: Path) -> None:
    """Mục 10: email không có khóa trong kết quả thì không có mục này."""
    panes = _panes(_page(tmp_path, lambda conn, emails: {2: "only two"}))

    assert DETAILS.search(panes[1]) is None
    assert "Cleaned version" not in panes[1]
    assert "raw body 1" in panes[1]
    assert DETAILS.search(panes[2]) is not None


def test_failing_function_keeps_page_and_logs_type_only_mục_10(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Mục 10: hàm ném lỗi thì trang vẫn hiện; log chỉ có tên loại lỗi."""

    def broken(conn: Any, emails: list[EmailView]) -> Mapping[int, str]:
        raise ValueError("SECRET-EMAIL-BODY")

    with caplog.at_level(logging.DEBUG):
        page = _page(tmp_path, broken)

    assert DETAILS.search(page) is None
    assert "raw body 1" in page
    assert "ValueError" in caplog.text
    assert "SECRET-EMAIL-BODY" not in caplog.text


def test_search_skips_cleaned_section_mục_10(tmp_path: Path) -> None:
    """Mục 10: ô tìm không tính chữ trong mục này.

    Không có trình chạy JS trong test: kiểm tra bộ chọn các phần tử bị bỏ khỏi chữ tìm kiếm
    (`querySelectorAll` đã có sẵn trong `shipment_detail.html`) có tính `.cleaned`.
    """
    page = _page(tmp_path, lambda conn, emails: {1: "one"})
    removed = re.search(r"copy\.querySelectorAll\(\s*([\"'])(.*?)\1\s*\)", page)

    assert removed is not None
    assert re.search(r"\.cleaned\b", removed.group(2))


def test_frontend_does_not_import_agent_mục_10() -> None:
    """Mục 10: `frontend` không import `agent`."""
    import falcon.frontend

    pattern = re.compile(r"^\s*(from|import)\s+falcon\.agent|^\s*from falcon import .*\bagent\b")
    for path in Path(falcon.frontend.__file__).parent.rglob("*.py"):
        for line in path.read_text(encoding="utf-8").splitlines():
            assert not pattern.search(line), f"{path.name}: {line}"

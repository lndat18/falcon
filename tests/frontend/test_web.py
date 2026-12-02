"""Test web (TestClient) với repository giả thay cho PostgreSQL."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from html import unescape
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from falcon.backend.shipments.models import (
    AttachmentInfo,
    EmailView,
    ShipmentDetail,
    ShipmentSummary,
    StoredAttachment,
    SyncStatus,
)
from falcon.frontend.app import create_app, sanitize_filename

SHA = "a" * 64
XSS = "<script>alert(1)</script>"


class FakePool:
    """Pool giả: `connection()` trả context manager."""

    @contextmanager
    def connection(self) -> Iterator[None]:
        yield None


class FakeRepo:
    """Repository giả có dữ liệu cố định."""

    last_query: str | None = None
    attachments: dict[int, StoredAttachment] = {}
    sync_status: SyncStatus | None = None
    unread_count: int = 0

    def __init__(self, conn: object) -> None:
        pass

    def list_shipments(self, query: str | None = None) -> list[ShipmentSummary]:
        FakeRepo.last_query = query
        return [
            ShipmentSummary(
                code="AE-49270",
                email_count=2,
                attachment_count=1,
                first_sent_at=None,
                latest_from="a@x.com",
                latest_sent_at=datetime(2026, 11, 23, 10, 0, tzinfo=UTC),
                latest_subject=XSS,
                unread_count=FakeRepo.unread_count,
            )
        ]

    def get_shipment_detail(self, code: str) -> ShipmentDetail | None:
        if code.upper() != "AE-49270":
            return None
        return ShipmentDetail(
            code="AE-49270",
            emails=[
                EmailView(
                    id=1,
                    subject=XSS,
                    from_addr="a@x.com",
                    to_addrs=["b@x.com"],
                    cc_addrs=["c@x.com"],
                    sent_at=None,
                    body_text=f"body {XSS} & <b>bold</b>",
                    attachments=[
                        AttachmentInfo(
                            id=5, filename="r.pdf", content_type="application/pdf", size_bytes=3
                        )
                    ],
                )
            ],
        )

    def get_attachment(self, attachment_id: int) -> StoredAttachment | None:
        return FakeRepo.attachments.get(attachment_id)

    def get_sync_status(self) -> SyncStatus | None:
        return FakeRepo.sync_status


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, data_dir: Path) -> TestClient:
    monkeypatch.setattr("falcon.frontend.app.ShipmentRepository", FakeRepo)
    FakeRepo.attachments = {}
    FakeRepo.last_query = None
    FakeRepo.sync_status = None
    FakeRepo.unread_count = 0
    return TestClient(create_app(cast("Any", FakePool()), data_dir))


def test_index_lists_and_escapes(client: TestClient) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    assert "/shipments/AE-49270" in resp.text
    assert XSS not in resp.text
    assert "&lt;script&gt;" in resp.text


@pytest.mark.parametrize("unread_count", [3, 0])
def test_index_marks_unread_rows(client: TestClient, unread_count: int) -> None:
    FakeRepo.unread_count = unread_count
    resp = client.get("/")
    assert ('class="code-unread"' in resp.text) is bool(unread_count)
    assert ('class="unread-badge"' in resp.text) is bool(unread_count)
    assert resp.headers["cache-control"] == "no-store"


def test_index_passes_query(client: TestClient) -> None:
    client.get("/", params={"q": "492"})
    assert FakeRepo.last_query == "492"


def test_index_query_too_long_is_422(client: TestClient) -> None:
    assert client.get("/", params={"q": "x" * 65}).status_code == 422


def test_query_value_is_escaped(client: TestClient) -> None:
    resp = client.get("/", params={"q": '"><script>x</script>'})
    assert "<script>x</script>" not in resp.text


def test_html_mail_renders_in_sandboxed_iframe(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = FakeRepo.get_shipment_detail

    def with_html(self: FakeRepo, code: str) -> ShipmentDetail | None:
        detail = original(self, code)
        assert detail is not None
        html = f'<p style="color:red">"do"</p>{XSS}'
        email = detail.emails[0].model_copy(update={"body_html": html})
        return detail.model_copy(update={"emails": [email]})

    monkeypatch.setattr(FakeRepo, "get_shipment_detail", with_html)

    page = client.get("/shipments/AE-49270").text

    sandbox = re.search(r'sandbox="([^"]*)"', page)
    assert sandbox is not None
    assert "allow-scripts" not in sandbox[1]
    assert "allow-forms" not in sandbox[1]
    srcdoc = re.search(r'data-srcdoc="([^"]*)"', page)
    assert srcdoc is not None  # không có dấu nháy lọt ra khỏi thuộc tính
    document = unescape(srcdoc[1])
    assert document.index("Content-Security-Policy") < document.index("color:red")
    assert "default-src 'none'" in document
    assert document.endswith(XSS)
    assert XSS not in page
    assert '<pre class="body">' not in page


def test_inline_image_served_only_for_safe_types(client: TestClient, tmp_path: Path) -> None:
    target = tmp_path / "attachments" / SHA
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"img")
    FakeRepo.attachments = {
        1: StoredAttachment(filename="a.png", sha256=SHA, content_type="image/png"),
        2: StoredAttachment(filename="a.svg", sha256=SHA, content_type="image/svg+xml"),
    }

    image = client.get("/inline/1")

    assert (image.status_code, image.content) == (200, b"img")
    assert image.headers["content-type"] == "image/png"
    assert image.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in image.headers["content-security-policy"]
    assert client.get("/inline/2").status_code == 404
    assert client.get("/inline/3").status_code == 404


def test_detail_groups_rows_and_loads_bodies_lazily(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = FakeRepo.get_shipment_detail
    sent = datetime.now(UTC)

    def many(self: FakeRepo, code: str) -> ShipmentDetail | None:
        detail = original(self, code)
        assert detail is not None
        base = detail.emails[0]
        emails = [
            base.model_copy(update={"id": i, "sent_at": sent, "body_html": "<p>x</p>"})
            for i in range(1, 4)
        ]
        return detail.model_copy(update={"emails": emails})

    monkeypatch.setattr(FakeRepo, "get_shipment_detail", many)

    page = client.get("/shipments/AE-49270").text

    assert "Today (3 message)" in page
    assert re.findall(r'href="#email-(\d+)"', page) == ["1", "2", "3"]
    assert " srcdoc=" not in page  # chỉ gán srcdoc bằng JS khi chọn mail
    assert page.count("data-srcdoc=") == 3


def test_unread_row_is_marked(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    original = FakeRepo.get_shipment_detail

    def unread(self: FakeRepo, code: str) -> ShipmentDetail | None:
        detail = original(self, code)
        assert detail is not None
        email = detail.emails[0].model_copy(update={"is_read": False})
        return detail.model_copy(update={"emails": [email]})

    monkeypatch.setattr(FakeRepo, "get_shipment_detail", unread)

    page = client.get("/shipments/AE-49270").text

    assert 'class="row unread"' in page
    assert "1 unread" in page


@pytest.mark.parametrize(
    ("filename", "media_type", "disposition"),
    [
        ("SED.pdf", "application/pdf", "inline"),
        ("note.txt", "text/plain; charset=utf-8", "inline"),
        ("page.html", "application/octet-stream", "attachment"),
        ("logo.svg", "application/octet-stream", "attachment"),
        ("sheet.xlsx", "application/octet-stream", "attachment"),
    ],
)
def test_view_opens_only_safe_types(
    client: TestClient, data_dir: Path, filename: str, media_type: str, disposition: str
) -> None:
    target = data_dir / "attachments" / SHA
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"data")
    FakeRepo.attachments = {
        1: StoredAttachment(filename=filename, sha256=SHA, content_type="text/html")
    }

    response = client.get("/view/1")

    assert response.status_code == 200
    assert response.headers["content-type"] == media_type
    assert response.headers["content-disposition"].startswith(disposition)
    assert response.headers["x-content-type-options"] == "nosniff"


def test_attachments_are_listed_before_body(client: TestClient) -> None:
    page = client.get("/shipments/AE-49270").text

    assert page.index('href="/view/5"') < page.index('<pre class="body">')
    assert 'href="/attachments/5"' in page


def test_detail_ok_and_body_escaped(client: TestClient) -> None:
    resp = client.get("/shipments/AE-49270")
    assert resp.status_code == 200
    assert XSS not in resp.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in resp.text
    assert "&lt;b&gt;bold&lt;/b&gt;" in resp.text
    assert 'href="/attachments/5"' in resp.text


def test_detail_unknown_is_404(client: TestClient) -> None:
    assert client.get("/shipments/AE-00000").status_code == 404


def test_attachment_download_headers(client: TestClient, data_dir: Path) -> None:
    (data_dir / "attachments").mkdir()
    (data_dir / "attachments" / SHA).write_bytes(b"pdfdata")
    FakeRepo.attachments = {7: StoredAttachment(filename='../ev"il.html', sha256=SHA)}

    resp = client.get("/attachments/7")

    assert resp.status_code == 200
    assert resp.content == b"pdfdata"
    disposition = resp.headers["content-disposition"]
    assert disposition.startswith("attachment")
    assert "/" not in disposition and "\\" not in disposition
    assert resp.headers["content-type"].startswith("application/octet-stream")
    assert resp.headers["x-content-type-options"] == "nosniff"


def test_attachment_unknown_is_404(client: TestClient) -> None:
    assert client.get("/attachments/99").status_code == 404


def test_attachment_file_missing_is_404(client: TestClient) -> None:
    FakeRepo.attachments = {7: StoredAttachment(filename="a.pdf", sha256=SHA)}
    assert client.get("/attachments/7").status_code == 404


@pytest.mark.parametrize("value", ["0", "-1", str(2**63), "abc"])
def test_attachment_id_out_of_range_is_422(client: TestClient, value: str) -> None:
    assert client.get(f"/attachments/{value}").status_code == 422


def test_attachment_max_bigint_is_404_not_error(client: TestClient) -> None:
    assert client.get(f"/attachments/{2**63 - 1}").status_code == 404


def test_docs_disabled(client: TestClient) -> None:
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("report.pdf", "report.pdf"),
        ("../../etc/passwd", "_.._etc_passwd"),
        ('a"b\\c/d', "a_b_c_d"),
        ("x\r\ny\x00z", "x__y_z"),
        ("", "attachment"),
        ("  ..  ", "attachment"),
    ],
)
def test_sanitize_filename(raw: str, expected: str) -> None:
    assert sanitize_filename(raw) == expected


def test_header_shows_logo(client: TestClient) -> None:
    assert 'src="/static/logo.png"' in client.get("/").text
    logo = client.get("/static/logo.png")
    assert logo.status_code == 200
    assert logo.headers["content-type"] == "image/png"


def test_header_warns_when_never_synced(client: TestClient) -> None:
    page = client.get("/").text
    assert 'class="sync sync-stale"' in page
    assert "Not synced yet" in page


def test_header_shows_recent_sync(client: TestClient) -> None:
    now = datetime.now(UTC)
    FakeRepo.sync_status = SyncStatus(last_attempt_at=now, last_success_at=now, last_error="")
    page = client.get("/shipments/AE-49270").text
    assert "Synced just now" in page
    assert 'class="sync"' in page


def test_health_reports_sync(client: TestClient) -> None:
    assert client.get("/health").json() == {
        "web": "ok",
        "sync": "stale",
        "last_success_at": None,
        "last_error": "",
    }
    now = datetime.now(UTC)
    FakeRepo.sync_status = SyncStatus(last_attempt_at=now, last_success_at=now, last_error="")
    assert client.get("/health").json()["sync"] == "ok"

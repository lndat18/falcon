"""Trang shipment và "Đúng hết" với nhóm AI (`ai_groups_spec.md` mục 1, 6, 7, 9).

Repository giả, dữ liệu bịa. Dấu ở hàng danh sách có class `ai-mark`, mục ở khung đọc `ai-note`.
"""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from html.parser import HTMLParser
from typing import Any, ClassVar, cast

import pytest
from fastapi.testclient import TestClient

from falcon.backend.shipments.ai_groups import AiGroup
from falcon.backend.shipments.models import EmailView, ShipmentDetail
from falcon.backend.shipments.parties import Channel, PartyDirectory
from falcon.frontend.app import create_app

CODE = "AE-100"
OPS = "ops@baylinkusa.com"
REASON_XSS = "<script>alert('reason')</script>"
EVIDENCE_XSS = "<img src=x onerror=alert('evidence')>"
_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta"})


class FakePool:
    @contextmanager
    def connection(self) -> Iterator[None]:
        yield None


def _email(id_: int, from_addr: str) -> EmailView:
    return EmailView(
        id=id_,
        subject=f"subject {id_}",
        from_addr=from_addr,
        to_addrs=[OPS],
        cc_addrs=[],
        sent_at=None,
        body_text="body",
        attachments=[],
    )


# Email 1 code gán được (agency); các email còn lại code để unknown.
EMAILS = [_email(1, "ken@agency.example")] + [
    _email(i, f"p{i}@nowhere.example") for i in range(2, 8)
]


class FakeShipments:
    def __init__(self, conn: object) -> None:
        pass

    def get_shipment_detail(self, code: str) -> ShipmentDetail | None:
        if code.upper() != CODE:
            return None
        return ShipmentDetail(code=CODE, emails=list(EMAILS))

    def get_sync_status(self) -> None:
        return None

    def count_unassigned_unread(self) -> int:
        return 0


class FakeGold:
    labels: ClassVar[dict[int, Channel]] = {}
    holdout: ClassVar[bool] = False
    accepted: ClassVar[list[dict[int, Channel]]] = []

    def __init__(self, conn: object) -> None:
        pass

    def get_labels(self, code: str) -> dict[int, Channel]:
        return dict(FakeGold.labels)

    def is_holdout(self, code: str) -> bool:
        return FakeGold.holdout

    def accept_groups(self, code: str, groups: dict[int, Channel]) -> int:
        FakeGold.accepted.append(dict(groups))
        return len(groups)


class FakeAi:
    rows: ClassVar[dict[int, AiGroup]] = {}
    calls: ClassVar[list[str]] = []

    def __init__(self, conn: object) -> None:
        pass

    def get_for_shipment(self, code: str) -> dict[int, AiGroup]:
        FakeAi.calls.append(code.upper())
        return dict(FakeAi.rows)


def _ai(
    email_id: int,
    status: str,
    party: str | None,
    confidence: str | None,
    reason: str | None = None,
    evidence: str | None = None,
) -> AiGroup:
    return AiGroup.model_validate(
        {
            "email_id": email_id,
            "status": status,
            "party": party,
            "confidence": confidence,
            "reason": reason or f"REASON-{email_id}",
            "evidence": evidence or f"EVIDENCE-{email_id}",
            "rules": [],
            "model": "haiku",
            "prompt_version": "v3.0",
            "rubric_version": "v001",
        }
    )


def _default_rows() -> dict[int, AiGroup]:
    return {
        1: _ai(1, "classified", "airline", "high"),  # cũ: code đã gán được
        2: _ai(2, "classified", "shipper", "high"),
        3: _ai(3, "classified", "agency", "medium"),
        4: _ai(4, "uncertain", "trucker", "low"),
        5: _ai(5, "uncertain", None, None),
        6: _ai(6, "error", None, None),
    }


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> TestClient:
    directory = PartyDirectory(domains={"agency.example": Channel.AGENCY})
    monkeypatch.setattr("falcon.frontend.app.ShipmentRepository", FakeShipments)
    monkeypatch.setattr("falcon.frontend.app.GoldRepository", FakeGold)
    monkeypatch.setattr("falcon.frontend.app.AiGroupRepository", FakeAi, raising=False)
    monkeypatch.setattr("falcon.frontend.app.load_party_directory", lambda *a, **k: directory)
    FakeGold.labels = {}
    FakeGold.holdout = False
    FakeGold.accepted = []
    FakeAi.rows = _default_rows()
    FakeAi.calls = []
    return TestClient(create_app(cast("Any", FakePool()), tmp_path))


class _Collector(HTMLParser):
    """Chữ của phần tử có class cho trước, gom theo email (`a`/`article` có `data-email-id`)."""

    def __init__(self, wanted: str) -> None:
        super().__init__()
        self.wanted = wanted
        self.found: list[tuple[int, str]] = []
        self._stack: list[tuple[str, int | None, bool]] = []
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _VOID:
            return
        data = dict(attrs)
        owner = data.get("data-email-id") if tag in ("a", "article") else None
        hit = self.wanted in (data.get("class") or "").split()
        if hit:
            self._text = []
        self._stack.append((tag, int(owner) if owner else None, hit))

    def handle_endtag(self, tag: str) -> None:
        while self._stack:
            name, _, hit = self._stack.pop()
            if hit:
                owner = next(o for _, o, _ in reversed(self._stack) if o is not None)
                self.found.append((owner, " ".join("".join(self._text).split())))
            if name == tag:
                return

    def handle_data(self, data: str) -> None:
        if any(hit for _, _, hit in self._stack):
            self._text.append(data)


def _elements(html: str, css_class: str) -> dict[int, set[str]]:
    parser = _Collector(css_class)
    parser.feed(html)
    result: dict[int, set[str]] = {}
    for owner, text in parser.found:
        result.setdefault(owner, set()).add(text)
    return result


def _page(client: TestClient) -> str:
    response = client.get(f"/shipments/{CODE}")
    assert response.status_code == 200
    return response.text


def _accept_form(html: str) -> dict[str, str]:
    match = re.search(r'<form id="gold-accept"[^>]*>', html)
    assert match is not None
    return dict(re.findall(r'(data-[\w-]+)="([^"]*)"', match.group(0)))


def _mismatched(html: str) -> set[int]:
    tags = re.findall(r'<a class="row[^"]*\bmismatch\b[^"]*"[^>]*?data-email-id="(\d+)"', html)
    return {int(i) for i in tags}


def test_row_marks(client: TestClient) -> None:
    """Mục 1, 7: `AI` khi đã vào nhóm, `AI? <nhóm>` khi là gợi ý; còn lại không có dấu."""
    assert _elements(_page(client), "ai-mark") == {
        2: {"AI"},
        3: {"AI? agency"},
        4: {"AI? trucker"},
    }


def test_reader_note_content(client: TestClient) -> None:
    """Mục 7: khung đọc có nhóm (hoặc "unknown"), mức chắc, lý do và câu trích."""
    notes = {k: " ".join(v) for k, v in _elements(_page(client), "ai-note").items()}
    assert set(notes) == {2, 3, 4, 5}
    for email_id, note in notes.items():
        assert "AI:" in note
        assert f"REASON-{email_id}" in note
        assert f"EVIDENCE-{email_id}" in note
    assert "shipper" in notes[2]
    assert "confident" in notes[2]
    assert "needs review" not in notes[2]
    assert "not sure" not in notes[2]
    assert "fairly confident" not in notes[2]
    assert "agency" in notes[3]
    assert "fairly confident, needs review" in notes[3]
    assert "trucker" in notes[4]
    assert "not sure, needs review" in notes[4]
    assert "unknown" in notes[5]
    assert "not sure, needs review" in notes[5]


def test_reason_and_evidence_are_escaped(client: TestClient) -> None:
    """Mục 7, 9: chữ do model viết từ email không tin cậy luôn được escape."""
    FakeAi.rows = {
        2: _ai(2, "classified", "shipper", "high", reason=REASON_XSS, evidence=EVIDENCE_XSS)
    }
    html = _page(client)
    assert REASON_XSS not in html
    assert EVIDENCE_XSS not in html
    assert "&lt;script&gt;alert(" in html
    assert "&lt;img src=x onerror=" in html


def test_stale_ai_row_not_shown_for_code_grouped_email(client: TestClient) -> None:
    """Mục 7, 9: code gán được thì không hiện gì của dòng AI."""
    html = _page(client)
    assert "REASON-1" not in html
    assert 1 not in _elements(html, "ai-mark")
    assert 1 not in _elements(html, "ai-note")


def test_holdout_page_does_not_read_ai(client: TestClient) -> None:
    """Mục 1, 7: shipment giữ riêng không đọc dòng AI, không hiện nhóm AI."""
    FakeGold.holdout = True
    html = _page(client)
    assert FakeAi.calls == []
    assert _elements(html, "ai-mark") == {}
    assert _elements(html, "ai-note") == {}
    assert "REASON-2" not in html


def test_accept_includes_only_applied_ai(client: TestClient) -> None:
    """Mục 7: "Đúng hết" gồm email code gán và AI `high`; không gồm `medium`/`uncertain`."""
    response = client.post(f"/shipments/{CODE}/gold/accept", follow_redirects=False)
    assert response.status_code == 303
    assert FakeGold.accepted == [{1: Channel.AGENCY, 2: Channel.SHIPPER}]


def test_accept_on_holdout_ignores_ai(client: TestClient) -> None:
    """Mục 7: giữ riêng thì "Đúng hết" không đọc dòng AI."""
    FakeGold.holdout = True
    response = client.post(f"/shipments/{CODE}/gold/accept", follow_redirects=False)
    assert response.status_code == 303
    assert FakeAi.calls == []
    assert FakeGold.accepted == [{1: Channel.AGENCY}]


def test_accept_form_counts_ai_emails(client: TestClient) -> None:
    """Mục 7: hộp xác nhận ghi rõ số email do AI gán."""
    form = _accept_form(_page(client))
    assert form["data-count"] == "2"
    assert form["data-ai-count"] == "1"


def test_accept_form_ai_count_skips_labeled(client: TestClient) -> None:
    """Mục 7: email đã có nhãn không được "Đúng hết" gán nên không tính."""
    FakeGold.labels = {2: Channel.SHIPPER}
    form = _accept_form(_page(client))
    assert form["data-count"] == "1"
    assert form["data-ai-count"] == "0"


def test_mismatch_compares_with_applied_ai_group(client: TestClient) -> None:
    """Mục 7: "Lệch" so nhãn với nhóm đang hiện (code hoặc AI)."""
    FakeGold.labels = {2: Channel.SHIPPER, 3: Channel.AGENCY, 4: Channel.TRUCKER}
    # 2 khớp nhóm AI; 3 và 4 chỉ là gợi ý nên vẫn lệch như unknown.
    assert _mismatched(_page(client)) == {3, 4}


def test_mismatch_when_label_differs_from_ai(client: TestClient) -> None:
    """Mục 7: nhãn khác nhóm AI `high` là lệch."""
    FakeGold.labels = {2: Channel.AGENCY}
    assert _mismatched(_page(client)) == {2}

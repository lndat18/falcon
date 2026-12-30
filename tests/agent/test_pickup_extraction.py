"""Phần xác định của trích xuất pickup (`pickup_extraction_spec.md` mục 2, 4, 5.2).

Không gọi model: `CallFn` giả. Tên, địa chỉ, domain đều bịa.
"""

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from falcon.agent.cleaning.signature_llm import pending_blocks
from falcon.agent.extraction import pickup as pickup_module
from falcon.agent.extraction.pickup import (
    Document,
    PickupInput,
    build_pickup_input,
    check_values,
    extract_pickup,
    inbound_numbers,
    merge_documents,
    number_emails,
    select_documents,
    shipper_numbers,
)
from falcon.backend.shipments.ai_groups import AiGroup
from falcon.backend.shipments.models import (
    AttachmentInfo,
    EmailView,
    ShipmentDetail,
    SignatureFields,
)
from falcon.backend.shipments.parties import Channel, PartyDirectory
from falcon.backend.shipments.pickup import (
    DocumentCandidate,
    PackageLine,
    PickupInfo,
    Sourced,
)

OPS = "ops@baylinkusa.com"
SHIPPER = "pat@acme-widgets.example"
AGENT = "kim@overseas.example"
STRANGER = "lee@nowhere.example"
DIRECTORY = PartyDirectory(
    domains={"acme-widgets.example": Channel.SHIPPER, "overseas.example": Channel.AGENCY}
)
START = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
MB = 1024 * 1024


def _email(
    email_id: int,
    hours: float | None,
    *,
    sender: str = SHIPPER,
    to: str = OPS,
    body: str = "hello",
    attachments: list[str] | None = None,
) -> EmailView:
    return EmailView(
        id=email_id,
        subject="AE-10001 pickup",
        from_addr=sender,
        to_addrs=[to],
        cc_addrs=[],
        sent_at=None if hours is None else START + timedelta(hours=hours),
        body_text=body,
        attachments=[
            AttachmentInfo(
                id=email_id * 100 + i, filename=name, content_type="application/pdf", size_bytes=10
            )
            for i, name in enumerate(attachments or [])
        ],
    )


def _ai(email_id: int, party: str, confidence: str = "high") -> AiGroup:
    return AiGroup.model_validate(
        {
            "email_id": email_id,
            "status": "classified",
            "party": party,
            "confidence": confidence,
            "reason": None,
            "evidence": None,
            "rules": [],
            "model": "haiku",
            "prompt_version": "v3.0",
            "rubric_version": None,
        }
    )


def _candidate(
    filename: str,
    *,
    email_id: int = 1,
    content_type: str = "application/pdf",
    size: int = 100,
    sha: str | None = None,
    hours: float = 0,
) -> DocumentCandidate:
    return DocumentCandidate(
        email_id=email_id,
        filename=filename,
        content_type=content_type,
        size_bytes=size,
        sha256=sha or f"sha-{filename}",
        sent_at=START + timedelta(hours=hours),
    )


def _v(
    value: str, *, email_id: int | None = 11, quote: str | None = None, filename: str | None = None
) -> Sourced:
    return Sourced(
        value=value,
        email_id=email_id,
        filename=filename,
        quote=value if quote is None else quote,
    )


# --- mục 5.2: đánh số và chọn email ---


def test_number_emails_by_time_then_id_undated_first() -> None:
    """Mục 5.2 `number_emails`."""
    emails = [_email(5, 2), _email(9, 1), _email(3, 1), _email(7, None)]
    numbered = number_emails(emails)
    assert {n: e.id for n, e in numbered.items()} == {1: 7, 2: 3, 3: 9, 4: 5}


def test_shipper_numbers_priority_gold_then_code_then_applied_ai() -> None:
    """Mục 2, 5.2: nhãn người duyệt, rồi nhóm code, rồi nhóm AI `high`."""
    numbered = number_emails(
        [
            _email(1, 1),  # code: shipper
            _email(2, 2),  # code: shipper, nhãn: agency
            _email(3, 3, sender=AGENT),  # code: agency, nhãn: shipper
            _email(4, 4, sender=STRANGER),  # code trống, AI high shipper
            _email(5, 5, sender=STRANGER),  # code trống, AI medium shipper
            _email(6, 6, sender=AGENT),  # code: agency, AI high shipper
            _email(7, 7, sender=STRANGER),  # code trống, AI high agency
            _email(8, 8, sender=STRANGER),  # không có gì
            _email(9, 9, sender=STRANGER),  # nhãn agency, AI high shipper
        ]
    )
    gold = {2: Channel.AGENCY, 3: Channel.SHIPPER, 9: Channel.AGENCY}
    ai = {
        4: _ai(4, "shipper"),
        5: _ai(5, "shipper", "medium"),
        6: _ai(6, "shipper"),
        7: _ai(7, "agency"),
        9: _ai(9, "shipper"),
    }
    assert shipper_numbers(numbered, gold, DIRECTORY, ai) == [1, 3, 4]


def test_shipper_numbers_include_both_directions() -> None:
    """Mục 2: lấy cả hai chiều."""
    numbered = number_emails([_email(1, 1, sender=OPS, to=SHIPPER), _email(2, 2)])
    assert shipper_numbers(numbered, {}, DIRECTORY, {}) == [1, 2]


def test_inbound_numbers_drops_baylink_senders() -> None:
    """Mục 4.3, 5.2 `inbound_numbers`."""
    numbered = number_emails(
        [_email(1, 1, sender=OPS, to=SHIPPER), _email(2, 2), _email(3, 3), _email(4, 4)]
    )
    assert inbound_numbers(numbered, [1, 2, 4], DIRECTORY) == [2, 4]


# --- mục 4.3, 5.2: chọn chứng từ ---


def test_select_documents_pdf_by_extension_or_type_newest_first() -> None:
    """Mục 5.2 `select_documents`."""
    candidates = [
        _candidate("old.pdf", content_type="application/octet-stream", hours=1),
        _candidate("NEW.PDF", content_type="application/octet-stream", hours=3),
        _candidate("scan", content_type="application/pdf", hours=2),
    ]
    chosen, skipped = select_documents(candidates)
    assert [c.filename for c in chosen] == ["NEW.PDF", "scan", "old.pdf"]
    assert skipped == []


def test_select_documents_images_dropped_silently_other_files_named() -> None:
    """Mục 1, 5.2: ảnh không nêu; docx, xls chỉ nêu tên."""
    candidates = [
        _candidate("logo.png", content_type="image/png"),
        _candidate("list.docx", content_type="application/msword"),
        _candidate("cost.xls", content_type="application/vnd.ms-excel"),
    ]
    chosen, skipped = select_documents(candidates)
    assert chosen == []
    assert sorted(skipped) == ["cost.xls", "list.docx"]


def test_select_documents_size_limit_is_ten_mib() -> None:
    """Mục 4.3, 5.2: trên 10 × 1024 × 1024 thì bỏ và nêu tên."""
    candidates = [_candidate("ok.pdf", size=10 * MB), _candidate("big.pdf", size=10 * MB + 1)]
    chosen, skipped = select_documents(candidates)
    assert [c.filename for c in chosen] == ["ok.pdf"]
    assert skipped == ["big.pdf"]


def test_select_documents_at_most_five_newest() -> None:
    """Mục 4.3: tối đa 5 file, mới nhất trước; phần vượt nêu tên."""
    candidates = [_candidate(f"f{i}.pdf", hours=i) for i in range(7)]
    chosen, skipped = select_documents(candidates)
    assert [c.filename for c in chosen] == ["f6.pdf", "f5.pdf", "f4.pdf", "f3.pdf", "f2.pdf"]
    assert sorted(skipped) == ["f0.pdf", "f1.pdf"]


def test_select_documents_dedupes_by_sha256_keeping_newest() -> None:
    """Mục 4.3, 5.2."""
    candidates = [
        _candidate("first.pdf", sha="same", hours=1),
        _candidate("resent.pdf", sha="same", hours=5),
        _candidate("other.pdf", hours=2),
    ]
    chosen, _ = select_documents(candidates)
    assert [c.filename for c in chosen] == ["resent.pdf", "other.pdf"]


# --- mục 4.2, 5.2: kiểm tra ---


def test_check_values_verifies_quote_ignoring_whitespace() -> None:
    """Mục 4.2: nguyên văn, bỏ khác biệt khoảng trắng."""
    info = PickupInfo(city=_v("Testville", quote="pickup   at\nTestville"))
    checked = check_values(info, {11: "Please pickup at Testville today"})
    assert checked.city is not None
    assert checked.city.verified is True


@pytest.mark.parametrize(
    "value",
    [
        _v("Testville", quote="Sampletown"),
        _v("Testville", quote=""),
        _v("Testville", email_id=12),
        _v("Testville", email_id=None),
        _v("Testville", filename="packing.pdf"),
    ],
    ids=["absent", "empty-quote", "other-email", "no-email", "from-file"],
)
def test_check_values_keeps_unverified_value(value: Sourced) -> None:
    """Mục 4.2, 5.2: giá trị giữ lại nhưng `verified=False`."""
    value = value.model_copy(update={"verified": True})
    checked = check_values(PickupInfo(city=value), {11: "Testville", 12: "nothing"})
    assert checked.city is not None
    assert (checked.city.value, checked.city.verified) == ("Testville", False)


def test_check_values_verifies_package_fields() -> None:
    """Mục 4.2: áp cho cả trường của nhóm kiện."""
    info = PickupInfo(packages=[PackageLine(length=_v("48", quote="48x40"))])
    checked = check_values(info, {11: "size 48x40x50"})
    assert checked.packages[0].length is not None
    assert checked.packages[0].length.verified is True


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("zip_code", "75999"),
        ("zip_code", "75999-1234"),
        ("state", "TX"),
        ("total_weight", "1,250.5"),
    ],
)
def test_check_values_accepts_valid_text_field(field: str, value: str) -> None:
    """Mục 4.2, 5.2."""
    checked = check_values(PickupInfo(**{field: _v(value)}), {11: value})
    assert getattr(checked, field).value == value
    assert checked.conflicts == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("zip_code", "7599"),
        ("zip_code", "759991"),
        ("zip_code", "75999-12"),
        ("zip_code", "ABCDE"),
        ("state", "Texas"),
        ("state", "T1"),
        ("total_weight", "0"),
        ("total_weight", "-5"),
        ("total_weight", "about 500"),
    ],
)
def test_check_values_removes_malformed_text_field(field: str, value: str) -> None:
    """Mục 5.2: xóa giá trị sai dạng và thêm dòng `"<tên trường>: ..."`."""
    checked = check_values(PickupInfo(**{field: _v(value)}), {11: value})
    assert getattr(checked, field) is None
    assert any(line.startswith(f"{field}:") for line in checked.conflicts)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("quantity", "0"),
        ("quantity", "-2"),
        ("quantity", "2.5"),
        ("quantity", "two"),
        ("length", "0"),
        ("width", "-40"),
        ("height", "tall"),
        ("weight_each", "0"),
    ],
)
def test_check_values_removes_malformed_package_field(field: str, value: str) -> None:
    """Mục 4.2, 5.2."""
    info = PickupInfo(packages=[PackageLine(**{field: _v(value)})])
    checked = check_values(info, {11: value})
    assert all(getattr(line, field) is None for line in checked.packages)
    assert any(line.startswith(f"{field}:") for line in checked.conflicts)


def test_check_values_accepts_valid_package_numbers() -> None:
    """Mục 5.2: số dương, cho phép thập phân và dấu phẩy hàng nghìn."""
    line = PackageLine(
        quantity=_v("3"),
        length=_v("47.5"),
        width=_v("40"),
        height=_v("50"),
        weight_each=_v("1,200"),
    )
    checked = check_values(PickupInfo(packages=[line]), {11: "3 47.5 40 50 1,200"})
    assert checked.conflicts == []
    assert checked.packages[0].quantity is not None
    assert checked.packages[0].weight_each is not None


def _weighted(total: str, unit: str | None = None) -> PickupInfo:
    return PickupInfo.model_validate(
        {
            "packages": [{"quantity": _v("4").model_dump(), "weight_each": _v("500").model_dump()}],
            "total_weight": _v(total).model_dump(),
            "total_weight_unit": unit,
        }
    )


@pytest.mark.parametrize(("total", "unit"), [("2000", None), ("2080", None), ("907", "kg")])
def test_check_values_total_weight_within_five_percent(total: str, unit: str | None) -> None:
    """Mục 4.2: lệch không quá 5% thì không báo."""
    assert check_values(_weighted(total, unit), {11: f"4 500 {total}"}).conflicts == []


@pytest.mark.parametrize("total", ["2200", "1800"])
def test_check_values_total_weight_mismatch(total: str) -> None:
    """Mục 4.2, 5.2: lệch quá 5% thì thêm conflict `total_weight`."""
    conflicts = check_values(_weighted(total), {11: f"4 500 {total}"}).conflicts
    assert len(conflicts) == 1
    assert conflicts[0].startswith("total_weight")


# --- mục 4.4, 5.2: gộp ---


def _f(value: str) -> Sourced:
    return Sourced(value=value, filename="packing.pdf")


def test_merge_fills_only_empty_fields() -> None:
    """Mục 4.4: PDF chỉ điền trường đang trống, giá trị mang tên file."""
    body = PickupInfo(city=_v("Testville"))
    docs = PickupInfo(zip_code=_f("75999"), total_weight=_f("300"), total_weight_unit="kg")
    merged = merge_documents(body, docs)
    assert merged.city == body.city
    assert merged.zip_code == docs.zip_code
    assert (merged.total_weight, merged.total_weight_unit) == (docs.total_weight, "kg")
    assert merged.conflicts == []


@pytest.mark.parametrize(
    ("field", "body", "doc"),
    [
        ("street", "120 Sample  Harbor Rd", "120 SAMPLE harbor rd"),
        ("total_weight", "1,200", "1200.0"),
    ],
)
def test_merge_equivalent_values_are_not_conflicts(field: str, body: str, doc: str) -> None:
    """Mục 5.2: gộp khoảng trắng, không phân biệt hoa thường, số so theo giá trị."""
    info = PickupInfo(**{field: _v(body)})
    merged = merge_documents(info, PickupInfo(**{field: _f(doc)}))
    assert merged.conflicts == []
    assert getattr(merged, field) == getattr(info, field)


def test_merge_different_value_keeps_body_and_records_conflict() -> None:
    """Mục 4.4."""
    body = PickupInfo(city=_v("Testville"))
    merged = merge_documents(body, PickupInfo(city=_f("Sampletown")))
    assert merged.city == body.city
    assert len(merged.conflicts) == 1
    assert merged.conflicts[0].startswith("city")


def test_merge_packages_taken_from_documents_when_body_has_none() -> None:
    """Mục 5.2."""
    docs = PickupInfo(
        packages=[PackageLine(quantity=_f("2"), length=_f("48"), dimension_unit="cm")]
    )
    assert merge_documents(PickupInfo(), docs).packages == docs.packages


def test_merge_packages_field_by_field_when_counts_match() -> None:
    """Mục 5.2: số nhóm bằng nhau thì gộp theo vị trí."""
    body = PickupInfo(packages=[PackageLine(quantity=_v("2")), PackageLine(quantity=_v("5"))])
    docs = PickupInfo(
        packages=[
            PackageLine(quantity=_f("2"), length=_f("48"), dimension_unit="in"),
            PackageLine(quantity=_f("6"), weight_each=_f("30"), weight_unit="kg"),
        ]
    )
    merged = merge_documents(body, docs)
    first, second = merged.packages
    assert first.quantity == body.packages[0].quantity
    assert (first.length, first.dimension_unit) == (docs.packages[0].length, "in")
    assert second.quantity == body.packages[1].quantity
    assert (second.weight_each, second.weight_unit) == (docs.packages[1].weight_each, "kg")
    assert len(merged.conflicts) == 1
    assert merged.conflicts[0].startswith("quantity")


def test_merge_different_package_counts_keeps_body() -> None:
    """Mục 5.2: khác số nhóm thì giữ `body` và thêm conflict `packages`."""
    body = PickupInfo(packages=[PackageLine(quantity=_v("2"))])
    docs = PickupInfo(packages=[PackageLine(length=_f("48")), PackageLine(length=_f("20"))])
    merged = merge_documents(body, docs)
    assert merged.packages == body.packages
    assert len(merged.conflicts) == 1
    assert merged.conflicts[0].startswith("packages")


def test_merge_concatenates_conflicts_and_skipped_files() -> None:
    """Mục 5.2."""
    merged = merge_documents(
        PickupInfo(conflicts=["a"], skipped_files=["x.docx"]),
        PickupInfo(conflicts=["b"], skipped_files=["y.xls"]),
    )
    assert merged.conflicts == ["a", "b"]
    assert merged.skipped_files == ["x.docx", "y.xls"]


# --- mục 4, 5.2: hai lượt gọi model ---


class FakeCall:
    """`CallFn` giả: trả lần lượt từng phản hồi (dict hoặc exception)."""

    def __init__(self, *responses: dict[str, object] | Exception) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, str, list[Document], str]] = []

    async def __call__(
        self, system: str, prompt: str, documents: Sequence[Document], model: str
    ) -> dict[str, object]:
        self.calls.append((system, prompt, list(documents), model))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


EMAIL_TEXT = "2 pallets 48x40x50 in, 500 lbs each. 120 Sample Harbor Rd, Testville TX 75999"
DOC = Document(filename="packing.pdf", data=b"%PDF-fake")


def _data(documents: list[Document] | None = None, skipped: list[str] | None = None) -> PickupInput:
    return PickupInput(
        code="AE-10001",
        prompt=f'<email n="3">{EMAIL_TEXT}</email>',
        email_texts={3: EMAIL_TEXT},
        email_ids={3: 41},
        documents=documents or [],
        skipped_files=skipped or [],
    )


def _r(value: str, quote: str | None = None, email: int | None = 3) -> dict[str, object]:
    return {"value": value, "email": email, "file": None, "quote": quote or value}


def _rf(value: str) -> dict[str, object]:
    return {"value": value, "email": None, "file": "packing.pdf", "quote": ""}


def _full_reply() -> dict[str, object]:
    return {
        "packages": [
            {
                "quantity": _r("2", "2 pallets"),
                "length": _r("48"),
                "width": _r("40"),
                "height": _r("50"),
                "dimension_unit": "in",
                "weight_each": _r("500"),
                "weight_unit": "lb",
            }
        ],
        "street": _r("120 Sample Harbor Rd"),
        "city": _r("Testville"),
        "state": _r("TX"),
        "zip_code": _r("75999"),
    }


def _without(*keys: str) -> dict[str, object]:
    return {k: v for k, v in _full_reply().items() if k not in keys}


def _extract(data: PickupInput, call: FakeCall, **kwargs: Any) -> PickupInfo:
    kwargs.setdefault("model", "sonnet")  # một model cho mọi lượt; định tuyến có test riêng
    return asyncio.run(extract_pickup(data, call=call, **kwargs))


def test_extract_complete_body_stops_after_first_call() -> None:
    """Mục 4: đủ trường bắt buộc thì không đọc PDF."""
    call = FakeCall(_full_reply())
    info = _extract(_data([DOC]), call)
    ((_, prompt, documents, model),) = call.calls
    assert documents == []
    assert EMAIL_TEXT in prompt
    assert model == "sonnet"
    assert info.missing == []
    assert info.city is not None
    assert (info.city.email_id, info.city.verified, info.city.filename) == (41, True, None)
    assert info.packages[0].quantity is not None
    assert info.packages[0].quantity.email_id == 41
    assert info.packages[0].dimension_unit == "in"


def test_extract_unknown_email_number_and_bad_quote() -> None:
    """Mục 4.2, 5.2: `#n` lạ thì `email_id=None`; quote sai thì chưa đối chiếu."""
    reply = _full_reply()
    reply["city"] = _r("Testville", email=99)
    reply["company"] = _r("Acme Widgets", "not in the email")
    info = _extract(_data(), FakeCall(reply))
    assert info.city is not None
    assert (info.city.email_id, info.city.verified) == (None, False)
    assert info.company is not None
    assert (info.company.email_id, info.company.verified) == (41, False)


def test_extract_checks_format_and_keeps_model_conflicts() -> None:
    """Mục 4.1, 4.2."""
    reply = _full_reply()
    reply["zip_code"] = _r("7599")
    reply["conflicts"] = ["weight_each: 450 ở thư cũ"]
    info = _extract(_data(), FakeCall(reply))
    assert info.zip_code is None
    assert info.missing == ["zip_code"]
    assert "weight_each: 450 ở thư cũ" in info.conflicts
    assert any(line.startswith("zip_code:") for line in info.conflicts)


def test_extract_passes_model_name() -> None:
    """Mục 5.2."""
    call = FakeCall(_full_reply())
    _extract(_data(), call, model="opus-x")
    assert call.calls[0][3] == "opus-x"


def test_extract_all_keys_optional() -> None:
    """Mục 5.2: mọi khóa đều được phép vắng."""
    info = _extract(_data(), FakeCall({}))
    assert info.packages == []
    assert info.missing == [
        "packages",
        "dimensions",
        "weight",
        "street",
        "city",
        "state",
        "zip_code",
    ]


def test_extract_missing_without_documents_calls_once() -> None:
    """Mục 4, 5.2: không có chứng từ thì không có lượt 2."""
    call = FakeCall(_without("zip_code"))
    info = _extract(_data(), call)
    assert len(call.calls) == 1
    assert info.missing == ["zip_code"]


def test_extract_second_pass_reads_documents_and_fills_gaps() -> None:
    """Mục 4.3, 4.4, 5.2: lượt 2 gửi PDF, nêu trường thiếu, kèm `pickup_documents.md`."""
    guide_path = Path(str(pickup_module.__file__)).parent / "pickup_documents.md"
    guide = guide_path.read_text(encoding="utf-8").strip()
    assert guide
    call = FakeCall(_without("zip_code"), {"zip_code": _rf("75999"), "city": _rf("Sampletown")})
    info = _extract(_data([DOC]), call)
    first, second = call.calls
    assert first[2] == []
    assert second[2] == [DOC]
    assert "zip_code" in second[1]
    assert guide in second[0]
    assert guide not in first[0]
    assert info.zip_code is not None
    assert (info.zip_code.value, info.zip_code.filename) == ("75999", "packing.pdf")
    assert (info.zip_code.email_id, info.zip_code.verified) == (None, False)
    assert info.city is not None
    assert info.city.value == "Testville"
    assert any(line.startswith("city") for line in info.conflicts)
    assert info.missing == []


def test_extract_second_pass_values_are_format_checked() -> None:
    """Mục 5.2: `check_values` chạy cả cho lượt 2."""
    call = FakeCall(_without("zip_code"), {"zip_code": _rf("75")})
    info = _extract(_data([DOC]), call)
    assert info.zip_code is None
    assert info.missing == ["zip_code"]
    assert any(line.startswith("zip_code:") for line in info.conflicts)


def test_extract_appends_skipped_files() -> None:
    """Mục 4.3, 5.2: file bị bỏ thì nêu tên."""
    info = _extract(_data(skipped=["big.pdf"]), FakeCall(_full_reply()))
    assert info.skipped_files == ["big.pdf"]


@pytest.mark.parametrize(
    "response",
    [RuntimeError("boom"), {"packages": "not-a-list"}],
    ids=["call-error", "bad-schema"],
)
def test_extract_first_pass_failure_raises(response: dict[str, object] | Exception) -> None:
    """Mục 4, 5.2: lượt 1 lỗi thì `RuntimeError`, không đọc PDF."""
    call = FakeCall(response)
    with pytest.raises(RuntimeError):
        _extract(_data([DOC]), call)
    assert len(call.calls) == 1


def test_extract_second_pass_failure_keeps_first_result() -> None:
    """Mục 4, 5.2: giữ lượt 1, thêm conflict `documents: ...`, không chép nội dung email."""
    call = FakeCall(_without("zip_code"), RuntimeError(f"failed on {EMAIL_TEXT}"))
    info = _extract(_data([DOC]), call)
    assert info.city is not None
    assert info.city.value == "Testville"
    assert info.missing == ["zip_code"]
    assert any(line.startswith("documents:") for line in info.conflicts)
    assert all(EMAIL_TEXT not in line for line in info.conflicts)


# --- mục 2, 5.2: dựng input ---


def _build(
    emails: list[EmailView],
    candidates: list[DocumentCandidate] | None = None,
    gold: dict[int, Channel] | None = None,
    ai: dict[int, AiGroup] | None = None,
    signatures: dict[str, SignatureFields] | None = None,
) -> PickupInput | None:
    return build_pickup_input(
        ShipmentDetail(code="AE-10001", emails=emails),
        gold=gold or {},
        ai=ai or {},
        directory=DIRECTORY,
        signatures=signatures or {},
        candidates=candidates or [],
        load_bytes=lambda sha: f"bytes:{sha}".encode(),
    )


@pytest.mark.parametrize(
    "emails",
    [
        [],
        [_email(1, 1, sender=AGENT)],
        [_email(1, 1, sender=OPS, to=SHIPPER)],
    ],
    ids=["no-email", "no-shipper", "outbound-only"],
)
def test_build_input_without_inbound_shipper_email_is_none(emails: list[EmailView]) -> None:
    """Mục 2, 5.2."""
    assert _build(emails) is None


def test_build_input_only_shipper_emails_numbered_like_web() -> None:
    """Mục 2: chỉ email shipper gửi đến (thư Baylink gửi đi bị loại), `#n` theo cả shipment."""
    emails = [
        _email(30, 3, body="MARK-THIRD 500 lbs"),
        _email(10, 1, sender=AGENT, body="MARK-FIRST"),
        _email(20, 2, sender=OPS, to=SHIPPER, body="MARK-SECOND please advise"),
    ]
    data = _build(emails)
    assert data is not None
    assert data.code == "AE-10001"
    assert sorted(data.email_texts) == [3]
    assert data.email_ids == {3: 30}
    assert "MARK-SECOND" not in data.prompt
    assert "MARK-THIRD" in data.email_texts[3]
    for number, text in data.email_texts.items():
        assert text in data.prompt
        assert f'n="{number}"' in data.prompt
    assert "MARK-FIRST" not in data.prompt


def test_build_input_uses_gold_and_ai_groups() -> None:
    """Mục 2: thứ tự ưu tiên nhóm."""
    emails = [_email(1, 1, body="MARK-ONE"), _email(2, 2, sender=STRANGER, body="MARK-TWO")]
    data = _build(emails, gold={1: Channel.AGENCY}, ai={2: _ai(2, "shipper")})
    assert data is not None
    assert sorted(data.email_texts) == [2]
    assert "MARK-ONE" not in data.prompt


def test_build_input_text_is_cleaned() -> None:
    """Mục 2: làm sạch bằng `build_extraction_input`, thư cũ trích dẫn không lặp lại."""
    old = "MARK-OLD two pallets ready Friday"
    reply = (
        f"New weight 500 lbs\n\nOn Mon, Nov 2, 2026 at 9:00 AM Pat <{SHIPPER}> wrote:\n> {old}\n"
    )
    data = _build([_email(1, 1, body=old), _email(2, 2, body=reply)])
    assert data is not None
    assert old in data.email_texts[1]
    assert "500 lbs" in data.email_texts[2]
    assert "MARK-OLD" not in data.email_texts[2]


def test_build_input_documents_only_from_inbound_shipper_emails() -> None:
    """Mục 4.3, 5.2: chứng từ của email shipper chiều đến, mới nhất trước; file bỏ thì nêu tên."""
    emails = [
        _email(1, 1, attachments=["in.pdf", "notes.docx"]),
        _email(2, 2, sender=OPS, to=SHIPPER, attachments=["out.pdf"]),
        _email(3, 3, sender=AGENT, attachments=["agent.pdf"]),
        _email(4, 4, attachments=["later.pdf"]),
    ]
    candidates = [
        _candidate("in.pdf", email_id=1, hours=1),
        _candidate("notes.docx", email_id=1, content_type="application/msword", hours=1),
        _candidate("out.pdf", email_id=2, hours=2),
        _candidate("agent.pdf", email_id=3, hours=3),
        _candidate("later.pdf", email_id=4, hours=4),
    ]
    data = _build(emails, candidates)
    assert data is not None
    assert data.documents == [
        Document(filename="later.pdf", data=b"bytes:sha-later.pdf"),
        Document(filename="in.pdf", data=b"bytes:sha-in.pdf"),
    ]
    assert data.skipped_files == ["notes.docx"]


# --- mục 5.2: đơn vị khi gộp, kiểm lại tổng cân, `file` ở lượt 1 ---


@pytest.mark.parametrize(
    ("body_unit", "doc_unit"), [("in", "cm"), ("in", None), (None, "cm")], ids=str
)
def test_merge_dimension_unit_mismatch_fills_nothing(
    body_unit: str | None, doc_unit: str | None
) -> None:
    """Mục 5.2 Đơn vị: `body` có kích thước, đơn vị khác (kể cả một bên `None`) thì không điền."""
    body = PickupInfo.model_validate(
        {"packages": [{"length": _v("48").model_dump(), "dimension_unit": body_unit}]}
    )
    docs = PickupInfo.model_validate(
        {
            "packages": [
                {
                    "width": _f("101").model_dump(),
                    "height": _f("127").model_dump(),
                    "dimension_unit": doc_unit,
                }
            ]
        }
    )
    merged = merge_documents(body, docs)
    assert merged.packages == body.packages
    assert any(line.startswith(("width", "height")) for line in merged.conflicts)


@pytest.mark.parametrize(("body_unit", "doc_unit"), [("lb", None), (None, "kg")], ids=str)
def test_merge_weight_each_unit_one_side_none_is_conflict(
    body_unit: str | None, doc_unit: str | None
) -> None:
    """Mục 5.2 Đơn vị: cùng số nhưng một bên không có đơn vị vẫn là mâu thuẫn."""
    body = PickupInfo.model_validate(
        {"packages": [{"weight_each": _v("500").model_dump(), "weight_unit": body_unit}]}
    )
    docs = PickupInfo.model_validate(
        {"packages": [{"weight_each": _f("500").model_dump(), "weight_unit": doc_unit}]}
    )
    merged = merge_documents(body, docs)
    assert merged.packages == body.packages
    assert any(line.startswith("weight_each") for line in merged.conflicts)


@pytest.mark.parametrize(("body_unit", "doc_unit"), [("lb", None), (None, "kg")], ids=str)
def test_merge_total_weight_unit_one_side_none_is_conflict(
    body_unit: str | None, doc_unit: str | None
) -> None:
    """Mục 5.2 Đơn vị: áp cho `total_weight`; đơn vị của `body` giữ nguyên."""
    body = PickupInfo.model_validate(
        {"total_weight": _v("1000").model_dump(), "total_weight_unit": body_unit}
    )
    docs = PickupInfo.model_validate(
        {"total_weight": _f("1000").model_dump(), "total_weight_unit": doc_unit}
    )
    merged = merge_documents(body, docs)
    assert (merged.total_weight, merged.total_weight_unit) == (body.total_weight, body_unit)
    assert any(line.startswith("total_weight") for line in merged.conflicts)


@pytest.mark.parametrize("total_in_body", [True, False], ids=["total-email", "total-file"])
def test_merge_rechecks_total_weight_across_sources(total_in_body: bool) -> None:
    """Mục 5.2: sau khi gộp, tổng ghi và tổng tính lệch quá 5% thì thêm conflict `total_weight`."""
    make_total, make_line = (_v, _f) if total_in_body else (_f, _v)
    total = PickupInfo(total_weight=make_total("2600"))
    lines = PickupInfo(
        packages=[PackageLine(quantity=make_line("4"), weight_each=make_line("500"))]
    )
    body, docs = (total, lines) if total_in_body else (lines, total)
    conflicts = merge_documents(body, docs).conflicts
    assert len(conflicts) == 1
    assert conflicts[0].startswith("total_weight")


def test_extract_first_pass_ignores_file() -> None:
    """Mục 5.2: lượt 1 bỏ qua `file`, giá trị vẫn là từ email."""
    reply = _full_reply()
    reply["city"] = {"value": "Testville", "email": 3, "file": "packing.pdf", "quote": "Testville"}
    info = _extract(_data(), FakeCall(reply))
    assert info.city is not None
    assert (info.city.filename, info.city.email_id, info.city.verified) == (None, 41, True)


# --- mục 4.5, 5.2: chữ ký ---

_ADDRESS = ("street", "city", "state", "zip_code")
_SIGNATURE_FILLS = ("company", *_ADDRESS, "contact_name", "phone", "email")


def _sig(value: str) -> Sourced:
    return Sourced(value=value, email_id=12, quote=value, verified=True)


def _office() -> PickupInfo:
    """Mọi trường chữ ký được phép điền."""
    values = [
        "Zeta Widgets",
        "9 Office Way",
        "Sampletown",
        "CA",
        "90001",
        "Pat Sample",
        "555-010-2233",
        "pat@acme-widgets.example",
    ]
    return PickupInfo(
        **{name: _sig(value) for name, value in zip(_SIGNATURE_FILLS, values, strict=True)}
    )


def test_merge_signature_fills_empty_fields_and_marks_them() -> None:
    """Mục 5.2 `merge_signature`: trường trống lấy của chữ ký, `from_signature=True`."""
    signature = _office()
    merged = pickup_module.merge_signature(PickupInfo(), signature)
    for name in _SIGNATURE_FILLS:
        value = getattr(merged, name)
        assert value is not None, name
        assert value.from_signature is True
        assert value.value == getattr(signature, name).value
        assert (value.email_id, value.verified) == (12, True)
    assert merged.conflicts == []


def test_merge_signature_keeps_existing_values() -> None:
    """Mục 5.2: trường đã có thì giữ; công ty, liên hệ khác nhau không tính là conflict."""
    known = PickupInfo(
        company=_v("Acme Widgets"),
        contact_name=_v("Lee Example"),
        phone=_v("555-000-1111"),
        email=_v("lee@acme-widgets.example"),
    )
    merged = pickup_module.merge_signature(known, _office())
    for name in ("company", "contact_name", "phone", "email"):
        assert getattr(merged, name) == getattr(known, name)
    assert merged.street is not None
    assert merged.street.from_signature is True
    assert merged.conflicts == []


def test_merge_signature_ignores_other_fields() -> None:
    """Mục 4.5, 5.2: không bao giờ điền kiện hàng, tổng cân hay trường khác."""
    others = ["total_weight", "ready_date", "pickup_hours", "reference", "commodity"]
    others += ["hazmat", "stackable", "transport_note"]
    signature = PickupInfo(
        packages=[PackageLine(quantity=_sig("2"), length=_sig("48"))],
        total_weight_unit="kg",
        **{name: _sig("7") for name in others},
    )
    merged = pickup_module.merge_signature(PickupInfo(), signature)
    assert merged.packages == []
    assert merged.total_weight_unit is None
    assert all(getattr(merged, name) is None for name in others)
    assert merged.conflicts == []
    known = PickupInfo(packages=[PackageLine(quantity=_v("5"))])
    assert pickup_module.merge_signature(known, signature).packages == known.packages


@pytest.mark.parametrize("part", _ADDRESS)
def test_merge_signature_different_address_takes_no_address(part: str) -> None:
    """Mục 5.2: một phần địa chỉ khác thì không lấy phần nào (kể cả `company`), một conflict."""
    body_value = {"street": "120 Sample Harbor Rd", "city": "Testville"}
    body_value |= {"state": "TX", "zip_code": "75999"}
    known = PickupInfo(**{part: _v(body_value[part])})
    merged = pickup_module.merge_signature(known, _office())
    assert getattr(merged, part) == getattr(known, part)
    assert all(getattr(merged, name) is None for name in ("company", *_ADDRESS) if name != part)
    assert len(merged.conflicts) == 1
    assert merged.conflicts[0].startswith("address")
    for name in ("contact_name", "phone", "email"):
        assert getattr(merged, name) is not None


def test_merge_signature_equivalent_address_is_not_a_conflict() -> None:
    """Mục 5.2: chuẩn hóa như `merge_documents` (khoảng trắng, hoa thường)."""
    known = PickupInfo(street=_v("9 OFFICE  way"), city=_v("sampletown"))
    merged = pickup_module.merge_signature(known, _office())
    assert (merged.street, merged.city) == (known.street, known.city)
    assert merged.zip_code is not None
    assert merged.zip_code.from_signature is True
    assert merged.company is not None
    assert merged.conflicts == []


def test_merge_signature_concatenates_conflicts() -> None:
    """Mục 5.2."""
    merged = pickup_module.merge_signature(PickupInfo(conflicts=["a"]), PickupInfo(conflicts=["b"]))
    assert merged.conflicts == ["a", "b"]


SIGNATURE_TEXT = "Pat Sample\nZeta Widgets\n9 Office Way, Sampletown CA 90001\nTel: 555-010-2233"
SIGNATURE_PROMPT = f'<signature n="3">{SIGNATURE_TEXT}</signature>'
CONTACT = "Pat Sample 555-010-2233"


def _signed(documents: list[Document] | None = None, body: str = EMAIL_TEXT) -> PickupInput:
    return PickupInput(
        code="AE-10001",
        prompt=f'<email n="3">{body}</email>',
        email_texts={3: body},
        email_ids={3: 41},
        signature_prompt=SIGNATURE_PROMPT,
        signature_texts={3: SIGNATURE_TEXT},
        documents=documents or [],
    )


def _signature_reply() -> dict[str, object]:
    return {
        "company": _r("Zeta Widgets"),
        "street": _r("9 Office Way"),
        "city": _r("Sampletown"),
        "state": _r("CA"),
        "zip_code": _r("90001"),
        "contact_name": _r("Pat Sample"),
        "phone": _r("555-010-2233"),
    }


def _with_contact(*without: str) -> dict[str, object]:
    reply = _full_reply()
    reply["contact_name"] = _r("Pat Sample")
    reply["phone"] = _r("555-010-2233")
    return {k: v for k, v in reply.items() if k not in without}


@pytest.mark.parametrize("field", [*_ADDRESS, "contact_name", "phone"])
def test_extract_reads_signature_when_address_or_contact_missing(field: str) -> None:
    """Mục 4.5, 5.2: lượt 3 gửi đúng `signature_prompt`, không gửi file."""
    call = FakeCall(_with_contact(field), {})
    _extract(_signed(body=f"{EMAIL_TEXT} {CONTACT}"), call, model="opus-x")
    assert len(call.calls) == 2
    _, prompt, documents, model = call.calls[1]
    assert (prompt, documents, model) == (SIGNATURE_PROMPT, [], "opus-x")


def test_extract_first_pass_does_not_see_signatures() -> None:
    """Mục 4: lượt 1 đọc thân thư, không có chữ ký."""
    call = FakeCall(_full_reply(), {})
    _extract(_signed(), call)
    assert SIGNATURE_TEXT not in call.calls[0][1]
    assert call.calls[1][1] == SIGNATURE_PROMPT


def test_extract_skips_signature_when_address_and_contact_known() -> None:
    """Mục 4.5: chỉ thiếu `company`, `email` hay kiện hàng thì không đọc chữ ký."""
    reply = _with_contact("packages")
    call = FakeCall(reply)
    info = _extract(_signed(body=f"{EMAIL_TEXT} {CONTACT}"), call)
    assert len(call.calls) == 1
    assert info.company is None


def test_extract_without_signature_has_no_third_call() -> None:
    """Mục 5.2: `signature_prompt` rỗng thì không có lượt 3."""
    call = FakeCall(_without("zip_code"))
    _extract(_data(), call)
    assert len(call.calls) == 1


def test_extract_signature_fills_gaps_only() -> None:
    """Mục 4.5, 5.2: quote đối chiếu theo chữ ký; giá trị được đánh dấu `from_signature`."""
    reply = _signature_reply()
    reply["packages"] = [{"quantity": _r("9")}]
    info = _extract(_signed(), FakeCall({"packages": _full_reply()["packages"]}, reply))
    for name in ("company", *_ADDRESS, "contact_name", "phone"):
        value = getattr(info, name)
        assert value is not None, name
        assert (value.from_signature, value.verified, value.email_id) == (True, True, 41)
    assert info.packages[0].quantity is not None
    assert info.packages[0].quantity.value == "2"
    assert info.packages[0].quantity.from_signature is False
    assert info.missing == []


def test_extract_signature_quote_checked_against_signature_only() -> None:
    """Mục 5.2: `check_values` theo `signature_texts`, không theo thân thư."""
    info = _extract(_signed(), FakeCall({}, {"city": _r("Testville")}))
    assert info.city is not None
    assert (info.city.from_signature, info.city.verified) == (True, False)


def test_extract_signature_values_are_format_checked() -> None:
    """Mục 5.2: lượt 3 cũng qua `check_values`."""
    info = _extract(_signed(), FakeCall(_without("zip_code"), {"zip_code": _r("90")}))
    assert info.zip_code is None
    assert info.missing == ["zip_code"]
    assert any(line.startswith("zip_code:") for line in info.conflicts)


def test_extract_order_is_body_then_documents_then_signature() -> None:
    """Mục 4: nguồn sau chỉ điền chỗ nguồn trước để trống."""
    call = FakeCall(
        _without("zip_code"),
        {"zip_code": _rf("75999")},
        {"zip_code": _r("90001"), "city": _r("Sampletown"), "phone": _r("555-010-2233")},
    )
    info = _extract(_signed([DOC]), call)
    assert [documents for _, _, documents, _ in call.calls] == [[], [DOC], []]
    assert call.calls[2][1] == SIGNATURE_PROMPT
    assert info.zip_code is not None
    assert (info.zip_code.value, info.zip_code.from_signature) == ("75999", False)
    assert info.city is not None
    assert info.city.value == "Testville"
    assert info.phone is not None
    assert info.phone.from_signature is True
    assert any(line.startswith("address") for line in info.conflicts)


def test_extract_signature_runs_after_document_failure() -> None:
    """Mục 5.2: lượt 2 lỗi vẫn xét lượt 3."""
    call = FakeCall(_without("zip_code"), RuntimeError("boom"), {"phone": _r("555-010-2233")})
    info = _extract(_signed([DOC]), call)
    assert len(call.calls) == 3
    assert info.phone is not None
    assert any(line.startswith("documents:") for line in info.conflicts)


def test_extract_signature_failure_keeps_previous_result() -> None:
    """Mục 5.2: lượt 3 lỗi thì giữ kết quả trước, thêm conflict `signature: ...`."""
    call = FakeCall(_without("zip_code"), RuntimeError(f"failed on {SIGNATURE_TEXT}"))
    info = _extract(_signed(), call)
    assert info.city is not None
    assert info.city.value == "Testville"
    assert info.missing == ["zip_code"]
    assert any(line.startswith("signature:") for line in info.conflicts)
    assert all("Office Way" not in line for line in info.conflicts)


def _signature_block(marker: str) -> str:
    return f"Regards,\nPat\n{marker} Freight LLC\n9 {marker} Office Way\nTel: 555-010-2233"


def _signed_emails() -> list[EmailView]:
    return [
        _email(1, 1, body=f"BODY-ONE 2 pallets\n\n{_signature_block('Zeta')}"),
        _email(2, 2, sender=OPS, to=SHIPPER, body=f"BODY-TWO ok\n\n{_signature_block('Omega')}"),
        _email(3, 3, body="BODY-THREE 500 lbs"),
    ]


def _extracted(emails: list[EmailView]) -> dict[str, SignatureFields]:
    found = {}
    for key, block in pending_blocks(emails, set()):
        marker = "Zeta" if "Zeta" in block else "Omega"
        found[key] = SignatureFields(
            company=f"{marker} Freight LLC", address=f"9 {marker} Office Way"
        )
    assert len(found) == 2
    return found


def test_build_input_separates_inbound_signatures() -> None:
    """Mục 4.5, 5.2: chữ ký không nằm trong `prompt`; chỉ lấy của email shipper đến."""
    emails = _signed_emails()
    data = _build(emails, signatures=_extracted(emails))
    assert data is not None
    for body in ("BODY-ONE", "BODY-THREE"):
        assert body in data.prompt
    assert "BODY-TWO" not in data.prompt  # thư Baylink gửi đi
    for text in (data.prompt, *data.email_texts.values()):
        assert "Office Way" not in text
        assert "Freight LLC" not in text
    assert list(data.signature_texts) == [1]
    assert "Zeta Freight LLC" in data.signature_texts[1]
    assert "9 Zeta Office Way" in data.signature_texts[1]
    block = '<signature n="1">'
    assert data.signature_prompt.count("<signature ") == 1
    assert block in data.signature_prompt
    assert "</signature>" in data.signature_prompt
    assert "9 Zeta Office Way" in data.signature_prompt
    assert "Omega" not in data.signature_prompt
    assert "BODY-" not in data.signature_prompt


def test_build_input_unextracted_signature_stays_in_body() -> None:
    """Mục 4.5: chữ ký chưa rút được thì vẫn nằm trong lượt 1."""
    data = _build(_signed_emails())
    assert data is not None
    assert "9 Zeta Office Way" in data.email_texts[1]
    assert (data.signature_prompt, data.signature_texts) == ("", {})


# --- mục 4: chọn model theo độ khó (không ép model) ---


def _routed(call: FakeCall, data: PickupInput) -> PickupInfo:
    return _extract(data, call, model=None)


def test_routing_keeps_haiku_when_email_is_enough() -> None:
    call = FakeCall(_full_reply())
    info = _routed(call, _data())
    assert [model for *_, model in call.calls] == ["haiku"]
    assert info.models == ["haiku"]


def test_routing_retries_with_sonnet_when_something_is_missing() -> None:
    call = FakeCall(_without("zip_code"), _full_reply())
    info = _routed(call, _data())
    assert [model for *_, model in call.calls] == ["haiku", "sonnet"]
    assert info.zip_code is not None
    assert info.models == ["haiku", "sonnet"]


def test_routing_retries_with_sonnet_when_haiku_fails() -> None:
    call = FakeCall(RuntimeError("x"), _full_reply())
    info = _routed(call, _data())
    assert [model for *_, model in call.calls] == ["haiku", "sonnet"]
    assert info.zip_code is not None


def test_routing_keeps_haiku_result_when_sonnet_fails() -> None:
    call = FakeCall(_without("zip_code"), RuntimeError("x"))
    info = _routed(call, _data())
    assert info.missing == ["zip_code"]
    assert info.packages

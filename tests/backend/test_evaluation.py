"""Test đo phân nhóm thuần (`classification_eval_spec.md` mục 5, 6, 7)."""

import pytest

from falcon.backend.shipments.evaluation import (
    PREDICTION_KEYS,
    EvalRow,
    GroupStats,
    evaluate,
    format_report,
    prediction_key,
)
from falcon.backend.shipments.parties import Channel, Direction, EmailGroup, GroupStatus

GROUPS = ("shipper", "agency", "airline", "warehouse", "trucker", "internal")


def _row(code: str, number: int, email_id: int, predicted: str, gold: Channel) -> EvalRow:
    return EvalRow(code=code, number=number, email_id=email_id, predicted=predicted, gold=gold)


def _rows() -> list[EvalRow]:
    # Cố ý không xếp theo (code, number) để kiểm tra thứ tự `errors`.
    return [
        _row("AE-2", 1, 4, "conflict", Channel.AGENCY),
        _row("AE-1", 1, 1, "agency", Channel.AGENCY),
        _row("AE-2", 2, 5, "airline", Channel.AIRLINE),
        _row("AE-1", 3, 3, "unknown", Channel.AIRLINE),
        _row("AE-1", 2, 2, "agency", Channel.SHIPPER),
    ]


def test_prediction_keys() -> None:
    """Mục 6: `PREDICTION_KEYS` đúng 8 khóa theo thứ tự."""
    assert PREDICTION_KEYS == (*GROUPS, "unknown", "conflict")


@pytest.mark.parametrize(
    ("group", "status", "expected"),
    [
        (Channel.AGENCY, GroupStatus.OK, "agency"),
        (Channel.INTERNAL, GroupStatus.OK, "internal"),
        (None, GroupStatus.UNKNOWN, "unknown"),
        (None, GroupStatus.CONFLICT, "conflict"),
    ],
)
def test_prediction_key(group: Channel | None, status: GroupStatus, expected: str) -> None:
    """Mục 6: `prediction_key` là tên nhóm, hoặc unknown/conflict."""
    email_group = EmailGroup(group=group, status=status, direction=Direction.IN)
    assert prediction_key(email_group) == expected


def test_evaluate_counts() -> None:
    """Mục 6: total, covered, correct, unknown, conflict."""
    report = evaluate(_rows())
    assert (report.total, report.covered, report.correct) == (5, 3, 2)
    assert (report.unknown, report.conflict) == (1, 1)


def test_evaluate_ratios() -> None:
    """Mục 6: coverage, accuracy_covered, accuracy_all."""
    report = evaluate(_rows())
    assert report.coverage == pytest.approx(3 / 5)
    assert report.accuracy_covered == pytest.approx(2 / 3)
    assert report.accuracy_all == pytest.approx(2 / 5)


def test_evaluate_per_group() -> None:
    """Mục 6: `per_group` đủ 6 nhóm; support/predicted/correct, precision/recall."""
    report = evaluate(_rows())
    assert set(report.per_group) == {Channel(g) for g in GROUPS}
    agency = report.per_group[Channel.AGENCY]
    assert (agency.support, agency.predicted, agency.correct) == (2, 2, 1)
    assert agency.precision == pytest.approx(0.5)
    assert agency.recall == pytest.approx(0.5)
    airline = report.per_group[Channel.AIRLINE]
    assert (airline.support, airline.predicted, airline.correct) == (2, 1, 1)
    assert airline.precision == pytest.approx(1.0)
    assert airline.recall == pytest.approx(0.5)
    shipper = report.per_group[Channel.SHIPPER]
    assert (shipper.support, shipper.predicted, shipper.correct) == (1, 0, 0)
    assert shipper.precision is None
    assert shipper.recall == pytest.approx(0.0)
    trucker = report.per_group[Channel.TRUCKER]
    assert (trucker.support, trucker.predicted, trucker.correct) == (0, 0, 0)
    assert trucker.precision is None
    assert trucker.recall is None


def test_group_stats_none_when_zero_denominator() -> None:
    """Mục 6: precision None khi predicted == 0; recall None khi support == 0."""
    stats = GroupStats(support=0, predicted=0, correct=0)
    assert stats.precision is None
    assert stats.recall is None
    assert GroupStats(support=4, predicted=2, correct=1).precision == pytest.approx(0.5)
    assert GroupStats(support=4, predicted=2, correct=1).recall == pytest.approx(0.25)


def test_evaluate_confusion() -> None:
    """Mục 5/6: ma trận (nhãn, code) đếm đúng."""
    confusion = evaluate(_rows()).confusion
    assert confusion[(Channel.AGENCY, "agency")] == 1
    assert confusion[(Channel.SHIPPER, "agency")] == 1
    assert confusion[(Channel.AIRLINE, "unknown")] == 1
    assert confusion[(Channel.AGENCY, "conflict")] == 1
    assert confusion[(Channel.AIRLINE, "airline")] == 1
    assert confusion.get((Channel.TRUCKER, "trucker"), 0) == 0
    assert sum(confusion.values()) == 5


def test_evaluate_errors_sorted_and_include_unknown_conflict() -> None:
    """Mục 6: errors = predicted != gold (kể cả unknown/conflict), xếp theo (code, number)."""
    errors = evaluate(_rows()).errors
    assert [(e.code, e.number, e.email_id) for e in errors] == [
        (("AE-1"), 2, 2),
        ("AE-1", 3, 3),
        ("AE-2", 1, 4),
    ]


def test_evaluate_empty() -> None:
    """Mục 6: không có dòng → mẫu số 0 cho `None`, không lỗi chia 0."""
    report = evaluate([])
    assert report.total == 0
    assert report.coverage is None
    assert report.accuracy_covered is None
    assert report.accuracy_all is None
    assert report.errors == []
    assert set(report.per_group) == {Channel(g) for g in GROUPS}


def test_accuracy_covered_none_when_nothing_covered() -> None:
    """Mục 6: chỉ có unknown thì coverage = 0 nhưng accuracy_covered = None."""
    report = evaluate([_row("AE-1", 1, 1, "unknown", Channel.AGENCY)])
    assert report.coverage == pytest.approx(0.0)
    assert report.accuracy_covered is None
    assert report.accuracy_all == pytest.approx(0.0)


def test_format_report_content() -> None:
    """Mục 5/6: header, độ phủ, độ đúng với dấu phẩy, ma trận, email sai."""
    text = format_report(evaluate(_rows()), "Bộ nhãn: 2 shipment")
    assert text.splitlines()[0] == "Bộ nhãn: 2 shipment"
    assert "Độ phủ: 3/5 = 60,0%" in text
    assert "unknown 1, conflict 1" in text
    assert "Đúng trên email code đã gán: 2/3 = 66,7%" in text
    assert "Đúng trên tất cả email có nhãn: 2/5 = 40,0%" in text
    assert "precision" in text
    assert "recall" in text
    assert "Ma trận (hàng = nhãn, cột = code)" in text
    assert "Email sai (3)" in text
    assert "AE-1 #2 email 2: code=agency nhãn=shipper" in text
    assert "AE-1 #3 email 3: code=unknown nhãn=airline" in text
    assert "AE-2 #1 email 4: code=conflict nhãn=agency" in text


def test_format_report_none_prints_dash() -> None:
    """Mục 6: giá trị None in `-`."""
    text = format_report(evaluate([]), "Bộ nhãn: 0 shipment")
    assert "-" in text
    assert "None" not in text
    shipper_line = next(ln for ln in text.splitlines() if ln.startswith("shipper"))
    assert "-" in shipper_line
    assert "None" not in shipper_line

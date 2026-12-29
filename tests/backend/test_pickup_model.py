"""Model và phép tính của `backend/shipments/pickup.py` (`pickup_extraction_spec.md` mục 5.1).

Dữ liệu bịa hoàn toàn.
"""

from typing import Any

import pytest

from falcon.backend.shipments.pickup import (
    TEXT_FIELDS,
    PackageLine,
    PickupInfo,
    Sourced,
    missing_required,
    total_weight_lb,
)

ALL_MISSING = ["packages", "dimensions", "weight", "street", "city", "state", "zip_code"]


def _s(value: str) -> Sourced:
    return Sourced(value=value)


def _line(**values: str | None) -> PackageLine:
    data: dict[str, Any] = {
        "quantity": "2",
        "length": "48",
        "width": "40",
        "height": "50",
        "weight_each": "500",
    }
    data.update(values)
    return PackageLine(**{k: None if v is None else _s(v) for k, v in data.items()})


def _complete(**changes: Any) -> PickupInfo:
    data: dict[str, Any] = {
        "packages": [_line()],
        "street": _s("120 Sample Harbor Rd, Dock 4"),
        "city": _s("Testville"),
        "state": _s("TX"),
        "zip_code": _s("75999"),
    }
    data.update(changes)
    return PickupInfo(**data)


def test_text_fields() -> None:
    """Mục 5.1: danh sách trường chữ và mỗi tên là một thuộc tính mặc định `None`."""
    assert TEXT_FIELDS == (
        "total_weight",
        "company",
        "street",
        "city",
        "state",
        "zip_code",
        "contact_name",
        "phone",
        "email",
        "ready_date",
        "pickup_hours",
        "reference",
        "commodity",
        "hazmat",
        "stackable",
        "transport_note",
    )
    info = PickupInfo()
    assert all(getattr(info, name) is None for name in TEXT_FIELDS)
    assert (info.packages, info.conflicts, info.missing, info.skipped_files) == ([], [], [], [])


def test_sourced_defaults() -> None:
    """Mục 5.1."""
    value = Sourced(value="x")
    assert (value.email_id, value.filename, value.quote, value.verified) == (None, None, "", False)
    assert value.from_signature is False


def test_missing_required_empty_info_lists_all_in_order() -> None:
    """Mục 5.1: thứ tự tên cố định."""
    assert missing_required(PickupInfo()) == ALL_MISSING


def test_missing_required_complete_info() -> None:
    """Mục 3, 5.1."""
    assert missing_required(_complete()) == []


@pytest.mark.parametrize("field", ["street", "city", "state", "zip_code"])
def test_missing_required_address_field(field: str) -> None:
    """Mục 3: đường, thành phố, bang, ZIP bắt buộc."""
    assert missing_required(_complete(**{field: None})) == [field]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ({"quantity": None}, ["packages"]),
        ({"length": None}, ["dimensions"]),
        ({"width": None}, ["dimensions"]),
        ({"height": None}, ["dimensions"]),
        ({"weight_each": None}, ["weight"]),
    ],
)
def test_missing_required_one_incomplete_line_among_several(
    line: dict[str, str | None], expected: list[str]
) -> None:
    """Mục 5.1: một nhóm kiện thiếu là đủ để báo thiếu."""
    assert missing_required(_complete(packages=[_line(), _line(**line)])) == expected


def test_missing_required_total_weight_replaces_weight_each() -> None:
    """Mục 3, 5.1: cân mỗi kiện hoặc tổng, một trong hai."""
    info = _complete(packages=[_line(weight_each=None)], total_weight=_s("1000"))
    assert missing_required(info) == []


def test_missing_required_no_packages_but_total_weight() -> None:
    """Mục 5.1: không có nhóm kiện nhưng có tổng cân thì không thiếu `weight`."""
    info = _complete(packages=[], total_weight=_s("1000"))
    assert missing_required(info) == ["packages", "dimensions"]


def test_total_weight_computed_from_lines_beats_stated_total() -> None:
    """Mục 4.2, 5.1: tổng `quantity × weight_each`."""
    info = PickupInfo(
        packages=[_line(quantity="2", weight_each="500"), _line(quantity="3", weight_each="100")],
        total_weight=_s("9999"),
    )
    assert total_weight_lb(info) == pytest.approx(1300.0)


@pytest.mark.parametrize("line", [{"quantity": None}, {"weight_each": None}])
def test_total_weight_falls_back_when_a_line_is_incomplete(line: dict[str, str | None]) -> None:
    """Mục 5.1: không đủ ở mọi nhóm thì lấy `total_weight`."""
    info = PickupInfo(packages=[_line(), _line(**line)], total_weight=_s("1,750"))
    assert total_weight_lb(info) == pytest.approx(1750.0)


def test_total_weight_without_packages() -> None:
    """Mục 5.1."""
    assert total_weight_lb(PickupInfo(total_weight=_s("640"))) == pytest.approx(640.0)


def test_total_weight_unit_kg_is_converted() -> None:
    """Mục 5.1: `LB_PER_KG = 2.20462`."""
    info = PickupInfo(total_weight=_s("100"), total_weight_unit="kg")
    assert total_weight_lb(info) == pytest.approx(220.462)


def test_total_weight_mixed_line_units() -> None:
    """Mục 5.1: đổi `kg` theo từng nhóm, đơn vị `None` coi là `lb`."""
    kg = _line(quantity="1", weight_each="100").model_copy(update={"weight_unit": "kg"})
    lb = _line(quantity="2", weight_each="10")
    assert total_weight_lb(PickupInfo(packages=[kg, lb])) == pytest.approx(240.462)


@pytest.mark.parametrize("info", [PickupInfo(), PickupInfo(packages=[_line(weight_each=None)])])
def test_total_weight_unknown(info: PickupInfo) -> None:
    """Mục 5.1: không tính được thì `None`."""
    assert total_weight_lb(info) is None


@pytest.mark.parametrize("from_file", ["quantity", "weight_each"])
def test_total_weight_email_total_beats_values_from_file(from_file: str) -> None:
    """Mục 5.1: email thắng chứng từ, tổng ghi trong email không bị số từ file thay."""
    value = Sourced(value="3", filename="packing.pdf")
    info = PickupInfo(
        packages=[_line(), _line().model_copy(update={from_file: value})],
        total_weight=_s("1,750"),
    )
    assert total_weight_lb(info) == pytest.approx(1750.0)

"""Test schema trích xuất: quy đổi đơn vị và tổng cân nặng tính bằng code."""

import pytest
from pydantic import ValidationError

from falcon.agent.extraction import LoadDetail, Package


def test_total_weight_multiplies_quantity_and_converts_kg() -> None:
    detail = LoadDetail(
        packages=[
            Package(quantity=2, weight=100),
            Package(quantity=1, weight=100, weight_unit="kg"),
        ]
    )
    assert detail.total_weight_lb == pytest.approx(200 + 220.462)


def test_total_weight_is_none_when_any_weight_unknown() -> None:
    detail = LoadDetail(packages=[Package(quantity=1, weight=652), Package(quantity=1)])
    assert detail.total_weight_lb is None


def test_total_weight_is_none_without_packages() -> None:
    assert LoadDetail().total_weight_lb is None


def test_package_rejects_non_positive_quantity() -> None:
    with pytest.raises(ValidationError):
        Package(quantity=0)

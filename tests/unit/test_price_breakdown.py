from decimal import Decimal

import pytest

from src.core.helpers.price_breakdown import price_breakdown_from_pricing_info


@pytest.mark.parametrize("effective", ["8.5", "10.2", "15.3", "42.5"])
def test_fixed_snapshot_projects_effective_price(effective: str) -> None:
    breakdown = price_breakdown_from_pricing_info(
        {"is_fixed": True, "base_rate": "10", "discount_percentage": "15", "rate": effective}
    )
    assert breakdown is not None
    assert breakdown.list_price == 10
    assert breakdown.adjustments[0].kind == "discount"
    assert breakdown.adjustments[0].name == "negotiated"
    assert breakdown.adjustments[0].amount == 1.5
    price = Decimal(str(breakdown.list_price))
    for adjustment in breakdown.adjustments:
        assert adjustment.rate is None
        assert adjustment.amount is not None
        price += Decimal(str(adjustment.amount)) * (-1 if adjustment.kind == "discount" else 1)
    assert price == Decimal(effective)


@pytest.mark.parametrize(
    "info",
    [
        {"is_fixed": False, "rate": None, "bid_price": 5},
        {"is_fixed": True, "rate": 10},
        {"is_fixed": True, "base_rate": "10", "rate": 10},
        {"is_fixed": True, "base_rate": "0", "rate": 0},
    ],
)
def test_snapshots_without_representable_adjustments_omit_breakdown(info: dict) -> None:
    assert price_breakdown_from_pricing_info(info) is None

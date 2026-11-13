from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from adcp.types.generated_poc.enums.adjustment_kind import PriceAdjustmentKind
from adcp.types.generated_poc.pricing_options.price_breakdown import Adjustment, PriceBreakdown


def price_breakdown_from_pricing_info(info: Mapping[str, Any]) -> PriceBreakdown | None:
    if not info.get("is_fixed") or info.get("base_rate") is None or info.get("rate") is None:
        return None
    base = Decimal(str(info["base_rate"]))
    if base <= 0:
        return None
    effective = Decimal(str(info["rate"]))
    discount = Decimal(str(info.get("discount_percentage", 0)))
    discounted = base * (1 - discount / 100)
    adjustments = []
    if discounted < base:
        adjustments.append(
            Adjustment(kind=PriceAdjustmentKind.discount, name="negotiated", amount=float(base - discounted))
        )
    if effective != discounted:
        adjustments.append(
            Adjustment(
                kind=PriceAdjustmentKind.fee if effective > discounted else PriceAdjustmentKind.discount,
                name="data_targeting",
                amount=float(abs(effective - discounted)),
            )
        )
    if not adjustments:
        return None
    return PriceBreakdown(list_price=float(base), adjustments=adjustments)

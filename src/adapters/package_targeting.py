from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from src.core.schemas import Targeting


@dataclass(frozen=True)
class PackageTargetingUpdate:
    media_buy_id: str
    package_id: str
    platform_line_item_id: str | None
    targeting_overlay: Targeting
    previous_overlay: Targeting
    rate: Decimal | None
    previous_rate: Decimal | None
    budget: Decimal
    pricing_model: str
    currency: str
    implementation_config: dict[str, Any]

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from decimal import Decimal
from math import prod
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.core.helpers.pricing_helpers import discounted_rate, parse_discount_percentage

if TYPE_CHECKING:
    from src.core.schemas import Targeting

Multiplier = Annotated[Decimal, Field(ge=1, allow_inf_nan=False, max_digits=12, decimal_places=6)]
RuleName = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^\S(?:.*\S)?$")]


class CustomTargetingPriceRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_id: RuleName
    adapter: Literal["gam"] = "gam"
    key: RuleName
    values: Annotated[list[RuleName], Field(min_length=1)] | None = None
    multiplier: Multiplier


class TargetingPricingRules(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    multiplier_mode: Literal["multiply", "highest"] = "multiply"
    geo_or_frequency_cap_multiplier: Multiplier = Decimal("1")
    custom_rules: list[CustomTargetingPriceRule] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_rules(self) -> "TargetingPricingRules":
        identifiers = [rule.rule_id for rule in self.custom_rules]
        if "geo_or_frequency_cap" in identifiers or len(set(identifiers)) != len(identifiers):
            raise ValueError("Custom pricing rule IDs must be unique and cannot be geo_or_frequency_cap.")
        definitions = [
            (rule.adapter, rule.key, frozenset(rule.values) if rule.values else None) for rule in self.custom_rules
        ]
        if len(set(definitions)) != len(definitions):
            raise ValueError("Custom pricing rules must have distinct targeting conditions.")
        return self


@dataclass(frozen=True)
class PriceAdjustment:
    rule_id: str
    multiplier: Decimal


@dataclass(frozen=True)
class TargetingPriceQuote:
    base_rate: Decimal
    discount_percentage: Decimal
    adjustments: tuple[PriceAdjustment, ...]
    effective_rate: Decimal


def pricing_info_with_quote(info: dict[str, Any], quote: TargetingPriceQuote) -> dict[str, Any]:
    return info | {
        "rate": float(quote.effective_rate),
        "base_rate": str(quote.base_rate),
        "discount_percentage": str(quote.discount_percentage),
        "targeting_adjustments": [
            {"rule_id": item.rule_id, "multiplier": str(item.multiplier)} for item in quote.adjustments
        ],
        "targeting_multiplier": str(prod((item.multiplier for item in quote.adjustments), start=Decimal("1"))),
    }


def calculate_targeting_rate(
    base_rate: Decimal,
    *,
    rules: TargetingPricingRules,
    has_geo_or_frequency_cap: bool,
    custom_key_values: Mapping[str, Collection[str]],
    discount_percentage: Decimal = Decimal("0"),
) -> TargetingPriceQuote:
    if not base_rate.is_finite() or base_rate < 0:
        raise ValueError("Base rate must be a finite nonnegative number.")
    discount = parse_discount_percentage(str(discount_percentage))
    adjustments = []
    if has_geo_or_frequency_cap and rules.geo_or_frequency_cap_multiplier != 1:
        adjustments.append(PriceAdjustment("geo_or_frequency_cap", rules.geo_or_frequency_cap_multiplier))
    for rule in rules.custom_rules:
        selected = custom_key_values.get(rule.key, ())
        if selected and (rule.values is None or set(selected).intersection(rule.values)) and rule.multiplier != 1:
            adjustments.append(PriceAdjustment(rule.rule_id, rule.multiplier))
    if rules.multiplier_mode == "highest" and adjustments:
        adjustments = [max(adjustments, key=lambda adjustment: adjustment.multiplier)]
    effective_rate = discounted_rate(base_rate, discount)
    for adjustment in adjustments:
        effective_rate *= adjustment.multiplier
    return TargetingPriceQuote(base_rate, discount, tuple(adjustments), effective_rate)


def quote_targeting_rate(
    base_rate: Decimal,
    overlay: "Targeting | None",
    rules: TargetingPricingRules,
    *,
    discount_percentage: Decimal = Decimal("0"),
) -> TargetingPriceQuote:
    from src.services.targeting_capabilities import FIELD_TO_DIMENSION, extract_gam_key_value_pairs

    has_geo = overlay is not None and any(
        bool(getattr(overlay, field, None))
        for field, dimension in FIELD_TO_DIMENSION.items()
        if dimension.startswith("geo_")
    )
    cap = overlay.frequency_cap if overlay is not None else None
    has_cap = cap is not None and bool(
        cap.max_impressions or cap.suppress or (cap.suppress_minutes is not None and cap.suppress_minutes > 0)
    )
    return calculate_targeting_rate(
        base_rate,
        rules=rules,
        has_geo_or_frequency_cap=has_geo or has_cap,
        custom_key_values=extract_gam_key_value_pairs(overlay),
        discount_percentage=discount_percentage,
    )

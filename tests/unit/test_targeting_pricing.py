from decimal import Decimal

import pytest
from pydantic import ValidationError

from src.core.helpers.targeting_pricing import (
    TargetingPricingRules,
    calculate_targeting_rate,
    pricing_info_with_quote,
    quote_targeting_rate,
)
from src.core.schemas import Targeting


@pytest.mark.parametrize(
    "has_geo_or_cap, selected_values, discount, expected",
    [
        (False, {}, "0", "5"),
        (True, {}, "0", "6"),
        (False, {"audience": ["sports"]}, "0", "6.25"),
        (True, {"audience": ["sports", "news"]}, "0", "7.5"),
        (True, {"audience": ["sports"]}, "10", "6.75"),
        (True, {"audience": ["unpriced"]}, "0", "6"),
        (False, {"other": ["sports"]}, "0", "5"),
    ],
)
def test_targeting_rate_matches_each_rule_once(
    has_geo_or_cap: bool, selected_values: dict[str, list[str]], discount: str, expected: str
) -> None:
    rules = TargetingPricingRules.model_validate(
        {
            "geo_or_frequency_cap_multiplier": "1.20",
            "custom_rules": [
                {"rule_id": "piano", "key": "audience", "values": ["sports", "news"], "multiplier": "1.25"}
            ],
        }
    )

    quote = calculate_targeting_rate(
        Decimal("5"),
        rules=rules,
        has_geo_or_frequency_cap=has_geo_or_cap,
        custom_key_values=selected_values,
        discount_percentage=Decimal(discount),
    )

    assert quote.effective_rate == Decimal(expected)
    assert quote.base_rate == Decimal("5")
    assert len(quote.adjustments) == len({adjustment.rule_id for adjustment in quote.adjustments})


@pytest.mark.parametrize("multiplier", ["0", "-1", "0.99", "NaN", "Infinity", "-Infinity"])
def test_targeting_pricing_rejects_invalid_multiplier(multiplier: str) -> None:
    with pytest.raises(ValidationError):
        TargetingPricingRules.model_validate({"geo_or_frequency_cap_multiplier": multiplier})


def test_targeting_pricing_defaults_to_no_premium() -> None:
    quote = calculate_targeting_rate(
        Decimal("5"), rules=TargetingPricingRules(), has_geo_or_frequency_cap=True, custom_key_values={}
    )

    assert quote.effective_rate == Decimal("5")
    assert quote.adjustments == ()


@pytest.mark.parametrize("has_matches", [False, True])
def test_highest_mode_applies_and_records_only_the_largest_matching_multiplier(has_matches: bool) -> None:
    rules = TargetingPricingRules.model_validate(
        {
            "multiplier_mode": "highest",
            "geo_or_frequency_cap_multiplier": "1.20",
            "custom_rules": [
                {"rule_id": "section", "key": "section", "multiplier": "1.25"},
                {"rule_id": "keyword", "key": "keyword", "multiplier": "1.25"},
                {"rule_id": "unmatched", "key": "unmatched", "multiplier": "2.00"},
            ],
        }
    )
    quote = calculate_targeting_rate(
        Decimal("10"),
        rules=rules,
        has_geo_or_frequency_cap=has_matches,
        custom_key_values={"section": ["news"], "keyword": ["sport"]} if has_matches else {},
        discount_percentage=Decimal("10"),
    )
    info = pricing_info_with_quote({}, quote)

    assert quote.effective_rate == Decimal("11.25" if has_matches else "9")
    assert info["targeting_multiplier"] == ("1.25" if has_matches else "1")
    assert info["targeting_adjustments"] == ([{"rule_id": "section", "multiplier": "1.25"}] if has_matches else [])


def test_targeting_pricing_settings_form_preserves_rules_when_selecting_highest() -> None:
    from src.admin.blueprints.settings import parse_targeting_pricing_rules

    rules = parse_targeting_pricing_rules(
        {
            "targeting_multiplier_mode": "highest",
            "geo_or_frequency_cap_multiplier": "1.20",
            "targeting_rule_section_key": "section",
            "targeting_rule_section_values": "news",
            "targeting_rule_section_multiplier": "1.25",
        }
    )

    assert rules is not None
    assert rules.multiplier_mode == "highest"
    assert rules.geo_or_frequency_cap_multiplier == Decimal("1.20")
    assert [(rule.key, rule.values, rule.multiplier) for rule in rules.custom_rules] == [
        ("section", ["news"], Decimal("1.25"))
    ]


@pytest.mark.parametrize("premium_alias", ["key_value_pairs", "key_values"])
def test_targeting_quote_prices_both_gam_custom_aliases(premium_alias: str) -> None:
    other_alias = "key_values" if premium_alias == "key_value_pairs" else "key_value_pairs"
    overlay = Targeting.model_validate(
        {"custom": {"gam": {premium_alias: {"audience": ["sports"]}, other_alias: {"audience": ["unpriced"]}}}}
    )
    rules = TargetingPricingRules.model_validate(
        {"custom_rules": [{"rule_id": "sports", "key": "audience", "values": ["sports"], "multiplier": "1.25"}]}
    )

    quote = quote_targeting_rate(Decimal("10"), overlay, rules)

    assert quote.effective_rate == Decimal("12.5")
    assert [adjustment.rule_id for adjustment in quote.adjustments] == ["sports"]

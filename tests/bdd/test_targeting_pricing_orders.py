from decimal import Decimal

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from src.core.schemas import Targeting
from tests.bdd.conftest import EnvRoute, _run_env_route
from tests.bdd.steps._outcome_helpers import wire_field
from tests.bdd.steps.generic._dispatch import dispatch_request
from tests.harness.create_request import build_create_request
from tests.harness.media_buy_create import MediaBuyCreateEnv


class TargetingOrderEnv(MediaBuyCreateEnv):
    def seed_targeting_order(self, pricing: str) -> dict:
        tenant, _, product, option = self.setup_media_buy_data()
        tenant.targeting_pricing_rules = {
            "geo_or_frequency_cap_multiplier": "1.2",
            "custom_rules": [
                {"rule_id": "segment", "key": "CxSegments", "values": ["female"], "multiplier": "1.25"},
                {"rule_id": "segment-any", "key": "CxSegments", "multiplier": "1.2"},
            ],
        }
        product.targeting_template = {
            "geo": ["US"],
            "selectable_key_value_pairs": {"CxSegments": {"values": ["female"]}},
        }
        option.rate = Decimal("10") if pricing == "fixed" else None
        option.is_fixed = pricing == "fixed"
        option.price_guidance = {"floor": 2.0} if pricing == "auction" else None
        self.order_option = option
        self._commit_factory_data()
        self.set_order_discount(Decimal("15"))
        request = build_create_request([(product.product_id, option.pricing_option_id)], budget=1020)
        if pricing == "auction":
            request["packages"][0]["bid_price"] = 5
        return request


@pytest.fixture(autouse=True)
def _harness_env(request, ctx):
    route = EnvRoute(
        tag="targeting-pricing-orders",
        env_builder=lambda config: TargetingOrderEnv(e2e_config=config),
    )
    yield from _run_env_route(request, ctx, route, ctx.get("e2e_config"))


@given(parsers.parse('a targeting-priced order catalog using "{pricing}" pricing'))
def given_catalog(ctx: dict, pricing: str) -> None:
    ctx["targeting_order_request"] = ctx["env"].seed_targeting_order(pricing)


@when(parsers.parse('the buyer orders targeting-priced inventory with overlay "{overlay}"'))
def when_order(ctx: dict, overlay: str) -> None:
    request = ctx["targeting_order_request"]
    request["idempotency_key"] = f"targeting-price-{overlay}-00000000"
    targeting = {}
    if overlay.startswith("geo"):
        targeting["geo_countries"] = ["LV"]
    if overlay in {"cap", "geo-cap"}:
        targeting["frequency_cap"] = {"max_impressions": 5, "per": "devices", "window": {"interval": 1, "unit": "days"}}
    if overlay == "geo-custom":
        targeting["custom"] = {"gam": {"key_value_pairs": {"CxSegments": ["female"]}}}
    request["packages"][0]["targeting_overlay"] = targeting
    dispatch_request(ctx, **request)


@then(parsers.parse("the targeted order saves rate {rate} and multiplier {multiplier}"))
def then_terms(ctx: dict, rate: str, multiplier: str) -> None:
    packages = wire_field(ctx, "packages")
    assert len(packages) == 1
    breakdown = packages[0]["price_breakdown"]
    assert Decimal(str(breakdown["list_price"])) == Decimal("10")
    effective_rate = Decimal(str(breakdown["list_price"]))
    for adjustment in breakdown["adjustments"]:
        assert adjustment["kind"] in {"discount", "fee"}
        direction = -1 if adjustment["kind"] == "discount" else 1
        if "rate" in adjustment:
            effective_rate *= 1 + direction * Decimal(str(adjustment["rate"]))
        else:
            effective_rate += direction * Decimal(str(adjustment["amount"]))
    assert effective_rate == Decimal(rate)
    saved = ctx["env"].saved_order_packages(wire_field(ctx, "media_buy_id"))
    assert set(saved) == {packages[0]["package_id"]}
    config = saved[packages[0]["package_id"]]
    info = config["pricing_info"]
    assert Decimal(str(info["rate"])) == Decimal(rate)
    assert Decimal(str(info["base_rate"])) == Decimal("10")
    assert Decimal(str(info["discount_percentage"])) == Decimal("15")
    assert Decimal(str(info["targeting_multiplier"])) == Decimal(multiplier)
    overlay = config["targeting_overlay"]
    request_package = ctx["targeting_order_request"]["packages"][0]
    assert config["product_id"] == request_package["product_id"]
    assert config["pricing_option_id"] == request_package["pricing_option_id"]
    assert Targeting.model_validate(overlay) == Targeting.model_validate(request_package["targeting_overlay"])
    expected = []
    if overlay.get("geo_countries") or overlay.get("frequency_cap"):
        expected.append(("geo_or_frequency_cap", Decimal("1.2")))
    if overlay.get("custom"):
        expected.extend([("segment", Decimal("1.25")), ("segment-any", Decimal("1.2"))])
    assert [(item["rule_id"], Decimal(str(item["multiplier"]))) for item in info["targeting_adjustments"]] == expected
    assert config["budget"] == 1020
    ctx["saved_targeting_package"] = config


@then("the buyer receives the saved targeted price without changing the budget")
def then_wire_terms(ctx: dict) -> None:
    packages = wire_field(ctx, "packages")
    assert len(packages) == 1
    assert packages[0]["budget"] == ctx["saved_targeting_package"]["budget"] == 1020
    assert packages[0]["pricing_option_id"] == ctx["targeting_order_request"]["packages"][0]["pricing_option_id"]


@then("the targeted auction retains bid 5 and floor 2 without fixed-price adjustments")
def then_auction(ctx: dict) -> None:
    packages = wire_field(ctx, "packages")
    assert len(packages) == 1
    saved = ctx["env"].saved_order_packages(wire_field(ctx, "media_buy_id"))
    info = saved[packages[0]["package_id"]]["pricing_info"]
    assert packages[0]["bid_price"] == 5
    assert "price_breakdown" not in packages[0]
    assert info == {"pricing_model": "cpm", "rate": None, "currency": "USD", "is_fixed": False, "bid_price": 5.0}
    assert ctx["env"].order_option.price_guidance == {"floor": 2.0}


scenarios("features/targeting_pricing_orders.feature")

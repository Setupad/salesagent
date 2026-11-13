from decimal import Decimal

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from src.core.database.models import Principal, Tenant
from tests.bdd.conftest import EnvRoute, _run_env_route
from tests.bdd.steps._outcome_helpers import wire_field
from tests.bdd.steps.generic._dispatch import dispatch_request
from tests.bdd.steps.package_forecast_refine import PackageForecastEnv
from tests.factories import PricingOptionFactory


class TargetingForecastEnv(PackageForecastEnv):
    def seed_targeting_catalog(self) -> None:
        self.seed_package_product("gam", overlay="LV Cxense Female")
        tenant = self._session.get(Tenant, self._tenant_id)
        principal = self._session.get(Principal, (self._tenant_id, self._principal_id))
        tenant.targeting_pricing_rules = {
            "geo_or_frequency_cap_multiplier": "1.2",
            "custom_rules": [
                {"rule_id": "segment", "key": "CxSegments", "values": ["female"], "multiplier": "1.25"},
                {"rule_id": "segment-any", "key": "CxSegments", "multiplier": "1.2"},
            ],
        }
        principal.discount_percentage = Decimal("15")
        self.other_pricing = PricingOptionFactory(
            product=self.product, pricing_option_id="cpm_other", rate=Decimal("20")
        )
        self.set_gam_availability(1000000, 1000000, 1000000)
        self._commit_factory_data()

    def set_provider_failure(self, failure: str) -> None:
        exception = (
            ValueError("Exact forecast unavailable") if failure == "value" else RuntimeError("Provider unavailable")
        )
        self.mock["gam_client"].return_value.get_service.return_value.getAvailabilityForecast.side_effect = exception

    def assert_targeted_forecast(self, rate: Decimal) -> None:
        calls = self.mock["gam_client"].return_value.get_service.return_value.getAvailabilityForecast.call_args_list
        assert len(calls) >= 1
        line_item = calls[-1].args[0]["lineItem"]
        assert line_item["costPerUnit"] == {"currencyCode": "USD", "microAmount": int(rate * 1000000)}
        assert line_item["primaryGoal"]["units"] == int(Decimal("1020000") / rate)

    def assert_catalog_prices(self) -> None:
        self._session.refresh(self.pricing)
        self._session.refresh(self.other_pricing)
        assert self.pricing.rate == Decimal("10")
        assert self.other_pricing.rate == Decimal("20")
        assert (
            self.product.targeting_template,
            self.product.implementation_config,
            self.product.forecast,
        ) == self.base_state


@pytest.fixture(autouse=True)
def _harness_env(request, ctx):
    route = EnvRoute(
        tag="targeting-pricing-forecast",
        env_builder=lambda config: TargetingForecastEnv(e2e_config=config),
    )
    yield from _run_env_route(request, ctx, route, ctx.get("e2e_config"))


@given("a targeting-priced forecast catalog with a 15 percent buyer discount")
def given_catalog(ctx: dict) -> None:
    ctx["env"].seed_targeting_catalog()


@given(parsers.parse('the targeting forecast provider fails with "{failure}"'))
def given_provider_failure(ctx: dict, failure: str) -> None:
    ctx["env"].set_provider_failure(failure)


@when(parsers.parse('the buyer checks targeting-priced packages with overlay "{overlay}"'))
def when_refine(ctx: dict, overlay: str) -> None:
    env = ctx["env"]
    targeting = {}
    if overlay != "none":
        targeting["geo_countries"] = ["LV"]
    if overlay == "geo-cap":
        targeting["frequency_cap"] = {"max_impressions": 5, "per": "devices", "window": {"interval": 1, "unit": "days"}}
    if overlay == "geo-custom":
        targeting["custom"] = {"gam": {"key_value_pairs": {"CxSegments": ["female"]}}}
    entry = {
        "scope": "product",
        "product_id": env.product.product_id,
        "package": {
            "pricing_option_id": env.pricing.pricing_option_id,
            "budget": 1020,
            "start_time": "2026-12-01T00:00:00Z",
            "end_time": "2026-12-31T23:59:59Z",
            "targeting_overlay": targeting,
        },
    }
    dispatch_request(ctx, buying_mode="refine", refine=[entry])


@then(parsers.parse("the selected forecast price is {rate} and the other fixed price is 17"))
def then_prices(ctx: dict, rate: str) -> None:
    assert all(outcome["status"] == "applied" for outcome in wire_field(ctx, "refinement_applied"))
    product = wire_field(ctx, "products")[0]
    prices = {option["pricing_option_id"]: Decimal(str(option["fixed_price"])) for option in product["pricing_options"]}
    assert prices == {
        ctx["env"].pricing.pricing_option_id: Decimal(rate),
        ctx["env"].other_pricing.pricing_option_id: Decimal("17"),
    }


@then(parsers.parse("GAM forecasts at {rate} with budget 1020"))
def then_forecast(ctx: dict, rate: str) -> None:
    assert wire_field(ctx, "products")[0]["forecast"]["points"][0]["availability_status"] == "available"
    ctx["env"].assert_targeted_forecast(Decimal(rate))


@then("targeting-priced discovery leaves the stored catalog unchanged")
def then_catalog(ctx: dict) -> None:
    assert len(wire_field(ctx, "products")) == 1
    ctx["env"].assert_catalog_prices()


@then("the failed targeting refinement leaves both discovery prices unchanged")
def then_failed_prices(ctx: dict) -> None:
    outcomes = wire_field(ctx, "refinement_applied")
    assert len(outcomes) == 1
    assert outcomes[0]["status"] == "unable"
    product = wire_field(ctx, "products")[0]
    assert "forecast" not in product
    assert {
        option["pricing_option_id"]: Decimal(str(option["fixed_price"])) for option in product["pricing_options"]
    } == {
        ctx["env"].pricing.pricing_option_id: Decimal("8.5"),
        ctx["env"].other_pricing.pricing_option_id: Decimal("17"),
    }


scenarios("features/targeting_pricing_forecast.feature")

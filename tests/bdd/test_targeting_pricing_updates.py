from collections.abc import Iterator
from decimal import Decimal

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from tests.bdd.steps._outcome_helpers import wire_field
from tests.bdd.steps.generic._dispatch import dispatch_request
from tests.harness.media_buy_update import TargetingMediaBuyUpdateEnv


@pytest.fixture(autouse=True)
def _harness_env(ctx: dict, integration_db: object) -> Iterator[None]:
    with TargetingMediaBuyUpdateEnv() as env:
        ctx["env"] = env
        yield


@given("a purchased package with saved targeting pricing terms")
def given_purchased_package(ctx: dict) -> None:
    ctx["targeting_update"] = ctx["env"].seed_targeting_update()


@when("the buyer updates the package targeting twice")
def when_update_twice(ctx: dict) -> None:
    for sequence in range(2):
        dispatch_request(ctx, **ctx["targeting_update"], idempotency_key=f"targeting-update-{sequence:016d}")
        assert wire_field(ctx, "media_buy_id") == ctx["env"].buy_id


@then("the updated targeting price is 12.75 from base 10 and discount 15")
def then_saved_terms(ctx: dict) -> None:
    assert wire_field(ctx, "affected_packages")[0]["package_id"] == ctx["env"].package_id
    saved = ctx["env"].saved_targeting_package()
    assert saved["targeting_overlay"]["geo_countries"] == ["LV"]
    info = saved["pricing_info"]
    assert Decimal(str(info["rate"])) == Decimal("12.75")
    assert Decimal(info["base_rate"]) == Decimal("10")
    assert Decimal(info["discount_percentage"]) == Decimal("15")
    assert Decimal(info["targeting_multiplier"]) == Decimal("1.5")
    assert saved["budget"] == 1000


@then("the adapter acknowledged both targeting updates at rate 12.75")
def then_adapter_terms(ctx: dict) -> None:
    calls = ctx["env"].mock["adapter"].return_value.update_package_targeting.call_args_list
    assert len(calls) == 4
    assert [call.kwargs for call in calls] == [{"dry_run": True}, {}, {"dry_run": True}, {}]
    for call in calls:
        assert call.args[0].rate == Decimal("12.75")
        assert [country.root for country in call.args[0].targeting_overlay.geo_countries] == ["LV"]


@given(parsers.parse('the targeting update case is "{case}"'))
def given_update_case(ctx: dict, case: str) -> None:
    ctx["env"].set_targeting_case(case)
    request = ctx["targeting_update"]
    if case == "mixed":
        request["packages"][0]["budget"] = 100
    elif case == "missing-package":
        request["packages"][0]["package_id"] = "missing"
    elif case == "multi-package":
        request["packages"].append({"package_id": "another", "targeting_overlay": {}})
    elif case == "revision":
        request["revision"] = ctx["env"].targeting_revision()
    elif case in {"custom", "invalid-custom", "soap-audience"}:
        overlay = request["packages"][0]["targeting_overlay"]
        overlay["frequency_cap"] = {"max_impressions": 5, "per": "devices", "window": {"interval": 1, "unit": "days"}}
        overlay["custom"] = {"gam": {"key_value_pairs": {"CxSegments": ["female"]}}}


@given(parsers.parse('the GAM line item is "{state}" with price "{price}"'))
def given_gam(ctx: dict, state: str, price: str) -> None:
    if price == "unchanged":
        ctx["env"].set_targeting_case("unchanged")
    ctx["env"].use_gam_targeting(state)
    if price == "unchanged":
        ctx["env"].gam_line_item["costPerUnit"]["microAmount"] = 12750000
    ctx["gam_original_stats"] = dict(ctx["env"].gam_line_item["stats"])


@when("the buyer submits the targeting update")
def when_submit(ctx: dict) -> None:
    ctx["before_targeting_update"] = ctx["env"].saved_targeting_package()
    ctx["before_targeting_revision"] = ctx["env"].targeting_revision()
    dispatch_request(ctx, **ctx["targeting_update"], idempotency_key="targeting-update-once-00000001")


@then(parsers.parse('the targeting update fails with "{code}" and recovery "{recovery}"'))
def then_failure(ctx: dict, code: str, recovery: str) -> None:
    ctx["result"].assert_wire_error(code, recovery=recovery)


@then("the stored targeting terms remain unchanged")
def then_unchanged(ctx: dict) -> None:
    assert ctx["env"].saved_targeting_package() == ctx["before_targeting_update"]


@then(parsers.parse('the targeting update saves rate "{rate}" and multiplier "{multiplier}"'))
def then_rate(ctx: dict, rate: str, multiplier: str) -> None:
    assert wire_field(ctx, "affected_packages")[0]["targeting_overlay"]["geo_countries"] == ["LV"]
    info = ctx["env"].saved_targeting_package()["pricing_info"]
    assert Decimal(str(info["rate"])) == Decimal(rate)
    assert Decimal(info["targeting_multiplier"]) == Decimal(multiplier)
    assert [item["rule_id"] for item in info["targeting_adjustments"]] == ["geo_or_frequency_cap", "segment"]


@then("GAM saves targeting with rate 12.75 and unchanged delivery history")
def then_gam_update(ctx: dict) -> None:
    assert wire_field(ctx, "media_buy_id") == ctx["env"].buy_id
    line_item = ctx["env"].gam_line_item
    assert line_item["costPerUnit"] == {"currencyCode": "USD", "microAmount": 12750000}
    assert line_item["targeting"]["inventoryTargeting"] == {
        "targetedAdUnits": [{"adUnitId": "999", "includeDescendants": True}]
    }
    assert line_item["targeting"]["geoTargeting"]["targetedLocations"] == [{"id": "2428"}]
    assert line_item["targeting"]["geoTargeting"]["excludedLocations"] == [{"id": "2840"}]
    assert line_item["stats"] == ctx["gam_original_stats"]
    assert ctx["env"].gam_service.updateLineItems.call_count == 1
    assert Decimal(str(ctx["env"].saved_targeting_package()["pricing_info"]["rate"])) == Decimal("12.75")


@then("GAM receives no mutations")
def then_gam_no_mutation(ctx: dict) -> None:
    ctx["env"].gam_service.updateLineItems.assert_not_called()


@then("the adapter receives no targeting calls")
def then_no_adapter_calls(ctx: dict) -> None:
    ctx["env"].mock["adapter"].return_value.update_package_targeting.assert_not_called()


@then("the targeting update succeeds and advances the revision")
def then_revision(ctx: dict) -> None:
    assert wire_field(ctx, "media_buy_id") == ctx["env"].buy_id
    assert wire_field(ctx, "revision") > ctx["before_targeting_revision"]
    assert ctx["env"].targeting_revision() == wire_field(ctx, "revision")


@then("the historical package retains rate 10.2")
def then_historical_rate(ctx: dict) -> None:
    assert wire_field(ctx, "media_buy_id") == ctx["env"].buy_id
    assert ctx["env"].saved_targeting_package()["pricing_info"] == {
        "pricing_model": "cpm",
        "currency": "USD",
        "rate": 10.2,
    }


@then("GAM replaces only the buyer audience and geo criteria")
def then_gam_buyer_replaced(ctx: dict) -> None:
    assert wire_field(ctx, "media_buy_id") == ctx["env"].buy_id
    targeting = ctx["env"].gam_line_item["targeting"]
    assert targeting["geoTargeting"] == {
        "targetedLocations": [{"id": "2428"}],
        "excludedLocations": [{"id": "2840"}],
    }
    assert targeting["customTargeting"]["logicalOperator"] == "AND"
    seller, buyer = targeting["customTargeting"]["children"]
    assert seller == {"logicalOperator": "AND", "children": [{"keyId": 200, "operator": "IS_NOT", "valueIds": [201]}]}
    assert buyer["children"] == [{"xsi_type": "CustomCriteria", "keyId": 100, "operator": "IS", "valueIds": [102]}]
    assert ctx["env"].gam_service.updateLineItems.call_count == 1


scenarios("features/targeting_pricing_updates.feature")

from decimal import Decimal

import pytest

from src.core.helpers.targeting_pricing import TargetingPricingRules
from src.core.tenant_context import TenantContext
from src.core.utils.tenant_utils import serialize_tenant_to_dict
from tests.factories import TenantFactory
from tests.helpers.admin_session import admin_auth_session

pytestmark = [pytest.mark.admin, pytest.mark.requires_db]


@pytest.fixture
def pricing_tenant(admin_client, factory_session):
    tenant = TenantFactory()
    admin_auth_session(admin_client, tenant.tenant_id)
    return tenant


def settings_url(tenant):
    return f"/tenant/{tenant.tenant_id}/settings/business-rules"


def test_unconfigured_tenant_has_no_adjustments(pricing_tenant):
    assert pricing_tenant.targeting_pricing_rules is None
    rules = TargetingPricingRules.model_validate(pricing_tenant.targeting_pricing_rules or {})
    assert rules.geo_or_frequency_cap_multiplier == Decimal("1")
    assert rules.custom_rules == []


def test_saves_rules_without_changing_other_tenant(admin_client, factory_session, pricing_tenant):
    other = TenantFactory()
    rules = {
        "geo_or_frequency_cap_multiplier": "1.20",
        "custom_rules": [
            {"rule_id": "audience", "adapter": "gam", "key": "audience", "values": None, "multiplier": "1.25"},
            {"rule_id": "placement", "adapter": "gam", "key": "placement", "values": ["top"], "multiplier": "1.3"},
        ],
    }
    response = admin_client.post(settings_url(pricing_tenant), json={"targeting_pricing_rules": rules})
    assert response.status_code == 200
    assert response.get_json() == {"success": True}
    factory_session.refresh(pricing_tenant)
    factory_session.refresh(other)
    assert TargetingPricingRules.model_validate(pricing_tenant.targeting_pricing_rules) == TargetingPricingRules(
        **rules
    )
    assert other.targeting_pricing_rules is None


@pytest.mark.parametrize(
    "rules",
    [
        {"geo_or_frequency_cap_multiplier": "0.99"},
        {"geo_or_frequency_cap_multiplier": "NaN"},
        {"custom_rules": [{"rule_id": "test", "key": "segment", "adapter": "mock", "multiplier": "1.25"}]},
        {"custom_rules": [{"rule_id": "test", "key": "", "multiplier": "1.25"}]},
        {"custom_rules": [{"rule_id": "test", "key": "segment", "values": [], "multiplier": "1.25"}]},
        {"custom_rules": [{"rule_id": "test", "key": "segment", "multiplier": "0.5"}]},
        {"custom_rules": [{"rule_id": "geo_or_frequency_cap", "key": "segment", "multiplier": "1.25"}]},
        {"custom_rules": [{"rule_id": "same", "key": key, "multiplier": "1.25"} for key in ["one", "two"]]},
        {"custom_rules": [{"rule_id": key, "key": "same", "multiplier": "1.25"} for key in ["one", "two"]]},
        [],
        "invalid",
    ],
)
def test_invalid_rules_leave_all_settings_unchanged(admin_client, factory_session, pricing_tenant, rules):
    original_template = pricing_tenant.order_name_template
    response = admin_client.post(
        settings_url(pricing_tenant),
        json={"targeting_pricing_rules": rules, "order_name_template": "Changed"},
    )
    assert response.status_code == 400
    assert "targeting_pricing_rules" in response.get_json()["errors"]
    factory_session.refresh(pricing_tenant)
    assert pricing_tenant.targeting_pricing_rules is None
    assert pricing_tenant.order_name_template == original_template


def test_omitted_rules_preserve_configuration(admin_client, factory_session, pricing_tenant):
    pricing_tenant.targeting_pricing_rules = TargetingPricingRules(geo_or_frequency_cap_multiplier=Decimal("1.4"))
    factory_session.commit()
    response = admin_client.post(settings_url(pricing_tenant), json={"order_name_template": "Changed"})
    assert response.status_code == 200
    factory_session.refresh(pricing_tenant)
    assert TargetingPricingRules.model_validate(
        pricing_tenant.targeting_pricing_rules
    ).geo_or_frequency_cap_multiplier == Decimal("1.4")


def test_unauthenticated_save_is_refused(admin_client, factory_session, pricing_tenant):
    with admin_client.session_transaction() as admin_session:
        admin_session.clear()
    response = admin_client.post(settings_url(pricing_tenant), json={"targeting_pricing_rules": {}})
    assert response.status_code in {302, 401}
    factory_session.refresh(pricing_tenant)
    assert pricing_tenant.targeting_pricing_rules is None


def test_form_saves_repeated_custom_rows(admin_client, factory_session, pricing_tenant):
    response = admin_client.post(
        settings_url(pricing_tenant),
        data={
            "geo_or_frequency_cap_multiplier": "1.20",
            "targeting_rule_audience_key": "audience",
            "targeting_rule_audience_values": " first \nsecond\n",
            "targeting_rule_audience_multiplier": "1.25",
            "targeting_rule_placement_key": "placement",
            "targeting_rule_placement_values": "",
            "targeting_rule_placement_multiplier": "1.5",
        },
    )
    assert response.status_code == 302
    factory_session.refresh(pricing_tenant)
    rules = TargetingPricingRules.model_validate(pricing_tenant.targeting_pricing_rules)
    assert rules.geo_or_frequency_cap_multiplier == Decimal("1.20")
    assert [(rule.rule_id, rule.key, rule.values, rule.multiplier) for rule in rules.custom_rules] == [
        ("audience", "audience", ["first", "second"], Decimal("1.25")),
        ("placement", "placement", None, Decimal("1.5")),
    ]


def test_projection_and_settings_page_preserve_rules(admin_client, factory_session, pricing_tenant):
    pricing_tenant.targeting_pricing_rules = {
        "geo_or_frequency_cap_multiplier": "1.20",
        "custom_rules": [{"rule_id": "audience", "key": "audience", "values": ["top"], "multiplier": "1.25"}],
    }
    factory_session.commit()
    factory_session.refresh(pricing_tenant)
    for context in [
        TenantContext.from_orm_model(pricing_tenant),
        TenantContext.from_dict(serialize_tenant_to_dict(pricing_tenant)),
        TenantContext.load(pricing_tenant.tenant_id),
    ]:
        assert context.targeting_pricing_rules == pricing_tenant.targeting_pricing_rules
    response = admin_client.get(f"/tenant/{pricing_tenant.tenant_id}/settings/business-rules")
    assert response.status_code == 200
    from bs4 import BeautifulSoup

    page = BeautifulSoup(response.data, "html.parser")
    assert page.select_one('[name="geo_or_frequency_cap_multiplier"]')["value"] == "1.20"
    assert page.select_one('[name="targeting_rule_audience_key"]')["value"] == "audience"
    assert page.select_one('[name="targeting_rule_audience_values"]').text == "top"
    assert page.select_one('[name="targeting_rule_audience_multiplier"]')["value"] == "1.25"


def test_clear_rules_restores_no_adjustments(admin_client, factory_session, pricing_tenant):
    pricing_tenant.targeting_pricing_rules = {"geo_or_frequency_cap_multiplier": "1.20"}
    factory_session.commit()
    response = admin_client.post(settings_url(pricing_tenant), json={"targeting_pricing_rules": None})
    assert response.status_code == 200
    factory_session.refresh(pricing_tenant)
    assert pricing_tenant.targeting_pricing_rules is None


def test_csrf_protects_save(admin_client, factory_session, pricing_tenant):
    admin_client.application.config["WTF_CSRF_ENABLED"] = True
    response = admin_client.post(settings_url(pricing_tenant), data={"geo_or_frequency_cap_multiplier": "1.20"})
    assert response.status_code == 400
    factory_session.refresh(pricing_tenant)
    assert pricing_tenant.targeting_pricing_rules is None


def test_rendered_csrf_token_saves_with_proxy_prefix(admin_client, factory_session, pricing_tenant):
    from bs4 import BeautifulSoup

    admin_client.application.config["WTF_CSRF_ENABLED"] = True
    response = admin_client.get(
        f"/tenant/{pricing_tenant.tenant_id}/settings/business-rules", environ_overrides={"SCRIPT_NAME": "/admin"}
    )
    assert response.status_code == 200
    page = BeautifulSoup(response.data, "html.parser")
    assert page.select_one('script[src="/admin/static/js/targeting-pricing-settings.js"]') is not None
    assert page.select_one('[name="geo_or_frequency_cap_multiplier"]')["value"] == "1"
    assert page.select("#targeting-pricing-rule-list .targeting-pricing-rule") == []
    token = page.select_one('#business-rules-form [name="csrf_token"]')["value"]
    assert token
    response = admin_client.post(
        settings_url(pricing_tenant),
        data={"csrf_token": token, "geo_or_frequency_cap_multiplier": "1.20"},
    )
    assert response.status_code == 302
    factory_session.refresh(pricing_tenant)
    assert pricing_tenant.targeting_pricing_rules == {"geo_or_frequency_cap_multiplier": "1.20", "custom_rules": []}

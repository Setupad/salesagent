from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask
from googleads.ad_manager import StatementBuilder

from src.adapters.gam.line_item_defaults import (
    GAMLineItemDefaults,
    GAMLineItemDefaultsError,
    list_line_item_dropdowns,
    validate_line_item_defaults,
)
from src.adapters.gam.managers.orders import GAMOrdersManager


@pytest.mark.parametrize(
    ("has_campaign_type", "allow_child_directed"), [(True, False), (True, True), (False, True), (False, False)]
)
def test_defaults_are_sent_for_every_new_line_item(has_campaign_type: bool, allow_child_directed: bool) -> None:
    sent: list[dict] = []

    class Client:
        def get_service(self, name):
            assert name == "LineItemService"
            return self

        def createLineItems(self, line_items):
            sent.extend(line_items)
            return [{"id": len(sent)}]

    packages = [
        SimpleNamespace(
            name=name, package_id=name, format_ids=[], creative_ids=[], impressions=1000, targeting_overlay=None
        )
        for name in ("Display", "Video")
    ]
    start = datetime(2026, 12, 4, tzinfo=UTC)
    manager = GAMOrdersManager(Client(), advertiser_id="1", trafficker_id="2")
    defaults = None
    if has_campaign_type or allow_child_directed:
        defaults = GAMLineItemDefaults.model_validate(
            {
                "network_code": "123",
                "campaign_type": {"field_id": "31", "option_id": "42"} if has_campaign_type else None,
                "allow_child_directed": allow_child_directed,
            }
        )
    assert manager.create_line_items(
        "10",
        packages,
        start,
        start + timedelta(days=1),
        {pkg.package_id: {"implementation_config": {"targeted_placement_ids": ["12"]}} for pkg in packages},
        package_pricing_info={
            pkg.package_id: {"pricing_model": "cpm", "rate": 5, "currency": "USD", "is_fixed": True} for pkg in packages
        },
        line_item_defaults=defaults,
    ) == ["1", "2"]
    assert len(sent) == 2
    for item in sent:
        assert item.get("childContentEligibility") == (
            ("ALLOWED" if allow_child_directed else "DISALLOWED") if defaults else None
        )
        if has_campaign_type:
            assert item["customFieldValues"] == [
                {"xsi_type": "DropDownCustomFieldValue", "customFieldId": 31, "customFieldOptionId": 42}
            ]
        else:
            assert "customFieldValues" not in item


def test_catalog_skips_other_field_types_and_validates_the_option() -> None:
    dropdown = {
        "id": 31,
        "name": "Campaign Type (LI)",
        "dataType": "DROP_DOWN",
        "options": [{"id": 42, "displayName": "cmp_Standard"}],
    }
    queries: list[str] = []

    class Client:
        network_code = "123"

        def get_service(self, name):
            assert name == "CustomFieldService"
            return self

        def get_statement_builder(self):
            return StatementBuilder()

        def getCustomFieldsByStatement(self, statement):
            query = statement["query"]
            queries.append(query)
            assert "entityType = :entityType AND isActive = :isActive" in query
            if "id = :id" in query:
                return {"results": [dropdown], "totalResultSetSize": 1}
            result = {"dataType": "STRING"} if query.endswith("OFFSET 0") else dropdown
            return {"results": [result], "totalResultSetSize": 2}

    client = Client()
    assert list_line_item_dropdowns(client) == [
        {"id": "31", "name": "Campaign Type (LI)", "options": [{"id": "42", "name": "cmp_Standard"}]}
    ]
    assert len(queries) == 2
    saved = GAMLineItemDefaults.model_validate(
        {"network_code": "123", "campaign_type": {"field_id": "31", "option_id": "43"}}
    )
    with pytest.raises(GAMLineItemDefaultsError, match="no longer available"):
        validate_line_item_defaults(saved, client)

    with pytest.raises(GAMLineItemDefaultsError, match="network changed"):
        validate_line_item_defaults(saved.model_copy(update={"network_code": "456"}), client)
    assert len(queries) == 3


def test_save_requires_csrf_and_does_not_write_defaults_for_another_network(monkeypatch) -> None:
    from src.admin.blueprints import settings
    from src.admin.utils import audit_decorator, helpers
    from src.core.database.repositories import adapter_config, uow

    app = Flask(__name__)
    app.secret_key = "test-session-key"
    app.register_blueprint(settings.settings_bp, url_prefix="/tenant/<tenant_id>/settings")

    config = SimpleNamespace(
        adapter_type="google_ad_manager",
        gam_network_code="123",
        gam_trafficker_id="42",
        gam_manual_approval_required=False,
        gam_auth_method="oauth",
        gam_refresh_token="test-token",
        gam_line_item_defaults=None,
    )
    db = Mock(info={})
    monkeypatch.setattr(uow, "get_db_session", lambda: nullcontext(db))
    monkeypatch.setattr(adapter_config.AdapterConfigRepository, "find_by_tenant", lambda _: config)
    monkeypatch.setattr(helpers, "is_super_admin", lambda _: True)
    monkeypatch.setattr(audit_decorator, "_get_or_create_audit_logger", lambda _: Mock())

    client = app.test_client()
    with client.session_transaction() as session:
        session["user"] = {"email": "admin@example.com"}
        session["business_rules_csrf_token"] = "test-csrf"

    url = "/tenant/test/settings/gam-line-item-defaults"
    assert client.put(url, json={"network_code": "123", "allow_child_directed": True}).status_code == 400
    headers = {"X-CSRFToken": "test-csrf"}
    assert (
        client.put(url, json={"network_code": "456", "allow_child_directed": True}, headers=headers).status_code == 409
    )
    db.commit.assert_not_called()

    payload = {"network_code": "123", "allow_child_directed": True, "campaign_type": None}
    assert client.put(url, json=payload, headers=headers).get_json() == {"success": True}
    assert config.gam_line_item_defaults == payload
    db.commit.assert_called_once_with()

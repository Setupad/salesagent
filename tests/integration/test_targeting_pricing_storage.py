from decimal import Decimal

import pytest
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import JSONB

from src.core.database.repositories.uow import TenantConfigUoW
from src.core.helpers.targeting_pricing import TargetingPricingRules
from src.core.tenant_context import TenantContext
from tests.factories import TenantFactory
from tests.integration.migration_helpers import run_alembic_downgrade, run_alembic_upgrade

pytestmark = [pytest.mark.integration, pytest.mark.requires_db]


def test_repository_round_trips_models_and_scopes_tenants(integration_db, factory_session):
    tenant = TenantFactory()
    other = TenantFactory()
    factory_session.commit()
    rules = TargetingPricingRules(
        geo_or_frequency_cap_multiplier=Decimal("1.20"),
        custom_rules=[{"rule_id": "audience", "key": "audience", "values": None, "multiplier": "1.25"}],
    )
    with TenantConfigUoW(tenant.tenant_id) as uow:
        assert uow.tenant_config.update_tenant(targeting_pricing_rules=rules) is True

    with TenantConfigUoW(tenant.tenant_id) as uow:
        stored = uow.tenant_config.get_tenant()
        assert TargetingPricingRules.model_validate(stored.targeting_pricing_rules) == rules
        assert TenantContext.from_orm_model(stored).targeting_pricing_rules == stored.targeting_pricing_rules
    with TenantConfigUoW(other.tenant_id) as uow:
        assert uow.tenant_config.get_tenant().targeting_pricing_rules is None
    with TenantConfigUoW("missing-tenant") as uow:
        assert uow.tenant_config.update_tenant(targeting_pricing_rules=rules) is False


def test_repository_rolls_back_rules_with_transaction(integration_db, factory_session):
    tenant = TenantFactory()
    factory_session.commit()
    with pytest.raises(ValueError, match="Cancel changes"):
        with TenantConfigUoW(tenant.tenant_id) as uow:
            uow.tenant_config.update_tenant(
                targeting_pricing_rules=TargetingPricingRules(geo_or_frequency_cap_multiplier=Decimal("1.20"))
            )
            raise ValueError("Cancel changes")
    with TenantConfigUoW(tenant.tenant_id) as uow:
        assert uow.tenant_config.get_tenant().targeting_pricing_rules is None


def test_migration_adds_nullable_json_and_downgrades(migration_db):
    engine, db_url = migration_db
    run_alembic_upgrade(db_url, "d3a9c6e8f210")
    assert "targeting_pricing_rules" not in {column["name"] for column in inspect(engine).get_columns("tenants")}

    run_alembic_upgrade(db_url, "e7c2a9d410bf")
    column = next(
        column for column in inspect(engine).get_columns("tenants") if column["name"] == "targeting_pricing_rules"
    )
    assert isinstance(column["type"], JSONB)
    assert column["nullable"] is True
    assert column["default"] is None

    run_alembic_downgrade(db_url, "d3a9c6e8f210")
    assert "targeting_pricing_rules" not in {column["name"] for column in inspect(engine).get_columns("tenants")}

"""MediaBuyUpdateEnv — unit test environment for _update_media_buy_impl.

Patches: MediaBuyUoW, _verify_principal,
         get_context_manager, get_adapter, get_audit_logger,
         ensure_tenant_context, get_db_session.

Usage::

    def test_something() -> None:
        with MediaBuyUpdateEnv() as env:
            env.set_media_buy(currency="EUR")
            env.set_currency_limit(min_package_budget=Decimal("100"))
            result = env.call_impl(packages=[{"package_id": "pkg-1", "budget": 50.0}])
            env.mock["uow"].return_value.currency_limits.get_for_currency.assert_called_with("EUR")
        assert isinstance(result, UpdateMediaBuyError)
        assert result.errors[0].code == "BUDGET_TOO_LOW"

Available mocks via env.mock:
    "uow"       -- MediaBuyUoW class mock (env.mock["uow"].return_value is the UoW instance)
    "verify"    -- _verify_principal mock
    "ctx_mgr"   -- get_context_manager mock
    "adapter"   -- get_adapter mock
    "audit"     -- get_audit_logger mock
    "db"        -- get_db_session mock

Fluent API:
    set_media_buy(...)       -- configure uow.media_buys.get_by_id return value
    set_currency_limit(...)  -- configure uow.currency_limits.get_for_currency return value
    call_impl(...)           -- build UpdateMediaBuyRequest and call _update_media_buy_impl
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, cast
from unittest.mock import MagicMock

from src.core.database.models import MediaBuy, MediaPackage, Product
from src.core.errors.details import EntityRefDetails
from src.core.schemas import Targeting, UpdateMediaBuySuccess
from tests.harness._base import BaseTestEnv, IntegrationEnv
from tests.harness._realize import realize_e2e

_MODULE = "src.core.tools.media_buy_update"
_DB_MODULE = "src.core.database.database_session"


class _SimpleClock:
    """Minimal clock for BDD date token resolution.

    Provides future_iso/past_iso/now_iso used by _resolve_date_token in
    given_media_buy.py. No-op for scenarios that don't use date tokens.
    """

    @staticmethod
    def _iso(dt: Any) -> str:
        # One formatter for all three accessors, minting what it produces: these are
        # clock-derived, reach dispatched payloads, and differ on every run. See
        # ``BaseTestEnv._ClockMixin._iso`` for the same reasoning and spelling.
        from tests.factories.mint import mint

        return mint(dt.isoformat().replace("+00:00", "Z"))

    def now_iso(self) -> str:
        from datetime import UTC, datetime

        return self._iso(datetime.now(UTC))

    def future_iso(self, days: int) -> str:
        from datetime import UTC, datetime, timedelta

        return self._iso(datetime.now(UTC) + timedelta(days=days))

    def past_iso(self, days: int) -> str:
        from datetime import UTC, datetime, timedelta

        return self._iso(datetime.now(UTC) - timedelta(days=days))


class MediaBuyUpdateEnv(BaseTestEnv):
    """Unit test environment for _update_media_buy_impl.

    All external dependencies are mocked. Fast, isolated.

    Fluent API:
        set_media_buy(...)       -- configure the media buy returned by uow.media_buys.get_by_id
        set_currency_limit(...)  -- configure the currency limit returned by uow.currency_limits
        call_impl(...)           -- call _update_media_buy_impl with an UpdateMediaBuyRequest

    Inspect interactions via:
        env.mock["uow"].return_value  -- the mock UoW instance (media_buys, currency_limits repos)
        env.mock["adapter"]           -- get_adapter mock
        env.mock["ctx_mgr"]           -- get_context_manager mock
    """

    MODULE = _MODULE
    EXTERNAL_PATCHES = {
        "uow": f"{_MODULE}.MediaBuyUoW",
        "verify": f"{_MODULE}._verify_principal",
        "ctx_mgr": f"{_MODULE}.get_context_manager",
        "adapter": f"{_MODULE}.get_adapter",
        "audit": f"{_MODULE}.get_audit_logger",
        "db": f"{_DB_MODULE}.get_db_session",
    }

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._uow_instance: MagicMock | None = None

    def _configure_mocks(self) -> None:
        mock_session = MagicMock()

        # UoW: session + media_buys + currency_limits repos
        self._uow_instance = MagicMock()
        self._uow_instance.session = mock_session
        self._uow_instance.media_buys = MagicMock()
        # Default media buy with non-terminal status so the state-machine
        # precondition guard in _update_media_buy_impl passes. Tests that
        # need a specific status call ``set_media_buy(status=...)``.
        _default_mb = MagicMock()
        _default_mb.status = "active"
        self._uow_instance.media_buys.get_by_id.return_value = _default_mb

        # The *_or_raise repository helpers delegate to the plain getters and raise
        # the typed not-found when absent. Wiring the mock the same way lets tests
        # configure get_by_id / get_package (return_value OR side_effect lists) and
        # drive both the direct and or-raise call paths with one setup — and the
        # not-found raise is the real typed error, not a bare MagicMock.
        _mb_repo = self._uow_instance.media_buys

        # Both stubs mirror the real helpers EXACTLY (src/core/database/repositories/
        # media_buy.py:77, :199): positional ids only, and the typed details model. They
        # used to take a ``context=`` keyword and forward it to the exception; a context is
        # written by the boundary alone now, the constructor takes no such argument, and a
        # stub that accepts one can only produce a call production would refuse.
        def _get_by_id_or_raise(media_buy_id: str) -> Any:
            media_buy = _mb_repo.get_by_id(media_buy_id)
            if media_buy is None:
                from src.core.exceptions import AdCPMediaBuyNotFoundError

                raise AdCPMediaBuyNotFoundError(details=EntityRefDetails(media_buy_id=media_buy_id))
            return media_buy

        def _get_package_or_raise(media_buy_id: str, package_id: str) -> Any:
            package = _mb_repo.get_package(media_buy_id, package_id)
            if package is None:
                from src.core.exceptions import AdCPPackageNotFoundError

                raise AdCPPackageNotFoundError(
                    details=EntityRefDetails(package_id=package_id, media_buy_id=media_buy_id),
                )
            return package

        _mb_repo.get_by_id_or_raise.side_effect = _get_by_id_or_raise
        _mb_repo.get_package_or_raise.side_effect = _get_package_or_raise

        # creatives repo: by default every referenced creative "exists" with an
        # approved status and no format restriction (uow.products.get_by_id
        # returns a product without format_ids). Tests that exercise the
        # rejection paths (missing/error/rejected/incompatible) override
        # get_by_ids or products.get_by_id.
        self._uow_instance.creatives = MagicMock()

        def _default_get_by_ids(creative_ids: list[str], principal_id: str) -> list[Any]:
            creatives = []
            for cid in creative_ids:
                cr = MagicMock()
                cr.creative_id = cid
                cr.status = "approved"
                cr.agent_url = None
                cr.format = "display_300x250"
                creatives.append(cr)
            return creatives

        self._uow_instance.creatives.get_by_ids.side_effect = _default_get_by_ids

        # products repo: default product has no format restriction so the
        # shared creative-format check is a no-op unless a test overrides it.
        self._uow_instance.products = MagicMock()
        _default_product = MagicMock()
        _default_product.format_ids = []
        self._uow_instance.products.get_by_id.return_value = _default_product

        self._uow_instance.currency_limits = MagicMock()
        self._uow_instance.__enter__ = MagicMock(return_value=self._uow_instance)
        self._uow_instance.__exit__ = MagicMock(return_value=False)
        self.mock["uow"].return_value = self._uow_instance

        # Default currency limit: no restrictions
        default_cl = MagicMock()
        default_cl.max_daily_package_spend = None
        default_cl.min_package_budget = Decimal("0")
        self._uow_instance.currency_limits.get_for_currency.return_value = default_cl

        # Context manager: workflow step
        mock_step = MagicMock()
        mock_step.step_id = "step_001"
        mock_ctx_mgr_instance = MagicMock()
        mock_ctx_mgr_instance.get_or_create_context.return_value = MagicMock(context_id="ctx_001")
        mock_ctx_mgr_instance.create_workflow_step.return_value = mock_step
        self.mock["ctx_mgr"].return_value = mock_ctx_mgr_instance

        # Adapter: no manual approval by default
        mock_adapter = MagicMock()
        mock_adapter.manual_approval_required = False
        mock_adapter.manual_approval_operations = []
        self.mock["adapter"].return_value = mock_adapter

        # Tenant context

        # Audit logger
        self.mock["audit"].return_value = MagicMock()

        # DB session (legacy path uses raw session)
        mock_cm = MagicMock()
        mock_cm.__enter__ = MagicMock(return_value=mock_session)
        mock_cm.__exit__ = MagicMock(return_value=False)
        self.mock["db"].return_value = mock_cm

    def setup_default_data(self, **tenant_kwargs: Any) -> tuple[Any, Any]:
        """Return mock tenant + principal for BDD Background steps.

        Unit env has no real DB. Returns lightweight mocks that satisfy
        the ctx["tenant"] / ctx["principal"] expectations from Background steps.
        ``tenant_kwargs`` (base-signature parity) are ignored — there is no
        tenant row to seed.
        """
        tenant = MagicMock()
        tenant.tenant_id = self._tenant_id
        tenant.name = "Test Tenant"
        principal = MagicMock()
        principal.principal_id = self._principal_id
        principal.name = "Test Principal"
        return tenant, principal

    # -- Fluent setup helpers -----------------------------------------------

    def set_media_buy(
        self,
        media_buy_id: str = "mb-001",
        currency: str = "USD",
        status: str = "active",
        start_time: Any = None,
        end_time: Any = None,
        **extra: Any,
    ) -> MagicMock:
        """Configure what uow.media_buys.get_by_id returns.

        Default status is "active" so the state-machine precondition guard
        in _update_media_buy_impl lets the request through. Pass
        ``status="paused"`` etc. to test other paths.

        Returns the mock MediaBuy for further customization.
        """
        mb = MagicMock()
        mb.media_buy_id = media_buy_id
        mb.currency = currency
        mb.status = status
        mb.start_time = start_time
        mb.end_time = end_time
        for k, v in extra.items():
            setattr(mb, k, v)
        assert self._uow_instance is not None
        self._uow_instance.media_buys.get_by_id.return_value = mb
        return mb

    def set_currency_limit(
        self,
        min_package_budget: Decimal | None = None,
        max_daily_package_spend: Decimal | None = None,
    ) -> MagicMock:
        """Configure what uow.currency_limits.get_for_currency returns.

        Returns the mock CurrencyLimit for further customization.
        """
        cl = MagicMock()
        cl.min_package_budget = min_package_budget
        cl.max_daily_package_spend = max_daily_package_spend
        assert self._uow_instance is not None
        self._uow_instance.currency_limits.get_for_currency.return_value = cl
        return cl

    # -- Impl call ----------------------------------------------------------

    def call_impl(self, media_buy_id: str = "mb-001", **kwargs: Any) -> Any:
        """Build an UpdateMediaBuyRequest and call _update_media_buy_impl.

        Accepts either ``req=<UpdateMediaBuyRequest>`` for pre-built requests
        (used by BDD dispatch_request) or flat kwargs to build a new request.
        """
        from src.core.schemas import UpdateMediaBuyRequest
        from src.core.tools.media_buy_update import _update_media_buy_impl

        req = kwargs.pop("req", None)
        if req is None:
            identity = kwargs.pop("identity", self.identity)
            req = UpdateMediaBuyRequest(
                account={"account_id": "acct_test"},
                idempotency_key="test-idem-key-0001",
                media_buy_id=media_buy_id,
                **kwargs,
            )
        else:
            identity = kwargs.pop("identity", self.identity)
        return _update_media_buy_impl(req=req, identity=identity)


def _realize_targeting_case(env: TargetingMediaBuyUpdateEnv, case: str) -> None:
    from tests.factories.core import set_adapter_test_behavior

    env._persist_targeting_case(case)
    if case == "adapter-failure":
        set_adapter_test_behavior(env, env._tenant_id, fail_on_update=True, recovery="transient")


class TargetingMediaBuyUpdateEnv(MediaBuyUpdateEnv, IntegrationEnv):
    use_real_db = True
    MCP_TOOL = "update_media_buy"
    A2A_SKILL = "update_media_buy"
    RESPONSE_MODEL = UpdateMediaBuySuccess
    REST_METHOD = "put"
    EXTERNAL_PATCHES = {"adapter": f"{_MODULE}.get_adapter"}
    setup_default_data = IntegrationEnv.setup_default_data

    def build_rest_body(self, **kwargs: Any) -> dict[str, Any]:
        return kwargs

    def call_via(self, transport: Any, **kwargs: Any) -> Any:
        from dataclasses import replace

        from tests.harness.client import AdCPTestClient
        from tests.harness.transport import NO_IDENTITY_OVERRIDE

        credential = kwargs.pop("credential", NO_IDENTITY_OVERRIDE)
        result = AdCPTestClient(self).call("update_media_buy", kwargs, transport, credential=credential)
        if result.error is None and result.wire_response is not None:
            return replace(result, payload=UpdateMediaBuySuccess.revive(result.wire_response))
        return result

    def _configure_mocks(self) -> None:
        adapter = self.mock["adapter"].return_value
        adapter.manual_approval_required = False
        adapter.manual_approval_operations = []

    def seed_targeting_update(self) -> dict[str, Any]:
        from tests.factories import MediaBuyFactory, MediaPackageFactory, ProductFactory

        tenant, principal = self.setup_default_data(human_review_required=False)
        account = self.setup_default_account()
        tenant.targeting_pricing_rules = {"geo_or_frequency_cap_multiplier": "1.5"}
        product = cast(Product, ProductFactory(tenant=tenant))
        buy = cast(
            MediaBuy,
            MediaBuyFactory(tenant=tenant, principal=principal, account_id=account.account_id, status="active"),
        )
        package = cast(
            MediaPackage,
            MediaPackageFactory(
                media_buy=buy,
                budget=Decimal("1000"),
                package_config={
                    "product_id": product.product_id,
                    "pricing_option_id": "cpm_usd_fixed",
                    "budget": 1000,
                    "targeting_overlay": {},
                    "pricing_info": {
                        "pricing_model": "cpm",
                        "is_fixed": True,
                        "currency": "USD",
                        "rate": 10.2,
                        "base_rate": "10",
                        "discount_percentage": "15",
                        "targeting_multiplier": "1.2",
                        "targeting_adjustments": [],
                    },
                },
            ),
        )
        self.buy_id = buy.media_buy_id
        self.REST_ENDPOINT = f"/api/v1/media-buys/{self.buy_id}"
        self.package_id = package.package_id
        self.seeded_package = package
        self.seeded_tenant = tenant
        self.seeded_product = product
        self._commit_factory_data()
        return {
            "account": {"account_id": account.account_id},
            "media_buy_id": self.buy_id,
            "packages": [{"package_id": self.package_id, "targeting_overlay": {"geo_countries": ["LV"]}}],
        }

    def saved_targeting_package(self) -> dict[str, Any]:
        from copy import deepcopy

        from src.core.database.repositories import MediaBuyUoW

        with MediaBuyUoW(self._tenant_id) as uow:
            assert uow.media_buys is not None
            return deepcopy(uow.media_buys.get_package_or_raise(self.buy_id, self.package_id).package_config)

    def targeting_revision(self) -> int:
        from src.core.database.repositories import MediaBuyUoW

        with MediaBuyUoW(self._tenant_id) as uow:
            assert uow.media_buys is not None
            return uow.media_buys.get_by_id_or_raise(self.buy_id).revision

    @realize_e2e(_realize_targeting_case)
    def set_targeting_case(self, case: str) -> None:
        from src.core.exceptions import AdCPAdapterError

        self._persist_targeting_case(case)
        if case == "adapter-failure":

            def refuse_applied(update: Any, *, dry_run: bool = False) -> None:
                if not dry_run:
                    raise AdCPAdapterError()

            self.mock["adapter"].return_value.update_package_targeting.side_effect = refuse_applied

    def _persist_targeting_case(self, case: str) -> None:
        from copy import deepcopy

        config = deepcopy(self.seeded_package.package_config)
        if case == "legacy":
            config["pricing_info"].pop("base_rate")
        elif case == "auction":
            config["pricing_info"] = {
                "pricing_model": "cpm",
                "is_fixed": False,
                "rate": None,
                "bid_price": 5,
                "currency": "USD",
            }
        elif case == "unchanged":
            config["pricing_info"]["rate"] = 12.75
        elif case == "custom":
            self.seeded_product.targeting_template = {"selectable_key_value_pairs": {"CxSegments": ["female", "male"]}}
            self.seeded_tenant.targeting_pricing_rules = {
                "geo_or_frequency_cap_multiplier": "1.5",
                "custom_rules": [{"rule_id": "segment", "key": "CxSegments", "multiplier": "2"}],
            }
        elif case == "legacy-no-rules":
            config["pricing_info"] = {"pricing_model": "cpm", "currency": "USD", "rate": 10.2}
            self.seeded_tenant.targeting_pricing_rules = {}
        elif case == "soap-audience":
            self.seeded_product.targeting_template = {"selectable_key_value_pairs": {"CxSegments": ["female", "male"]}}
            config["targeting_overlay"] = {
                "geo_countries": ["EE"],
                "geo_countries_exclude": ["LT"],
                "custom": {"gam": {"key_value_pairs": {"CxSegments": ["male"]}}},
            }
        from src.core.database.repositories import MediaBuyUoW

        self._commit_factory_data()
        with MediaBuyUoW(self._tenant_id) as uow:
            assert uow.media_buys is not None
            uow.media_buys.update_package_config(self.buy_id, self.package_id, config)
        assert self._session is not None
        self._session.refresh(self.seeded_package)

    def use_gam_targeting(self, state: str) -> None:
        from copy import deepcopy
        from datetime import UTC, datetime, timedelta

        from src.adapters.gam.managers.orders import GAMOrdersManager
        from src.adapters.gam.managers.targeting import GAMTargetingManager
        from src.adapters.google_ad_manager import GoogleAdManager

        tomorrow = datetime.now(UTC) + timedelta(days=3)
        config = deepcopy(self.seeded_package.package_config)
        config["platform_line_item_id"] = "12345"
        from src.core.database.repositories import MediaBuyUoW

        with MediaBuyUoW(self._tenant_id) as uow:
            assert uow.media_buys is not None
            uow.media_buys.update_package_config(self.buy_id, self.package_id, config)
        self.gam_line_item: dict[str, Any] = {
            "id": 12345,
            "orderId": self.buy_id,
            "status": "DRAFT" if state == "unstarted" else "DELIVERING",
            "startDateTime": {
                "date": {"year": tomorrow.year, "month": tomorrow.month, "day": tomorrow.day},
                "hour": 0,
                "minute": 0,
                "second": 0,
                "timeZoneID": "UTC",
            },
            "stats": {"impressionsDelivered": 0 if state == "unstarted" else 1000, "clicksDelivered": 0},
            "targeting": {
                "inventoryTargeting": {"targetedAdUnits": [{"adUnitId": "999", "includeDescendants": True}]},
                "geoTargeting": {"excludedLocations": [{"id": "2840"}]},
            },
            "frequencyCaps": [],
            "primaryGoal": {"units": 98039, "goalType": "LIFETIME", "unitType": "IMPRESSIONS"},
            "costPerUnit": {"currencyCode": "USD", "microAmount": 10200000},
        }
        self.gam_service = MagicMock()
        if state == "ambiguous":
            self.gam_line_item["targeting"]["geoTargeting"]["targetedLocations"] = [{"id": "233"}]
        self.gam_service.getLineItemsByStatement.side_effect = lambda statement: {
            "results": [deepcopy(self.gam_line_item)]
        }

        def update_remote(items: list[dict]) -> list[dict]:
            self.gam_line_item = deepcopy(items[0])
            return items

        self.gam_service.updateLineItems.side_effect = update_remote
        client = MagicMock()
        client.get_service.return_value = self.gam_service
        adapter = object.__new__(GoogleAdManager)
        adapter.manual_approval_required = False
        adapter.manual_approval_operations = set()
        adapter.targeting_manager = GAMTargetingManager(
            self._tenant_id, targeting_config={"custom_targeting_keys": {"unused": "1"}}
        )
        adapter.orders_manager = GAMOrdersManager(client)
        if config.get("targeting_overlay", {}).get("custom"):
            from types import SimpleNamespace

            gam_client = MagicMock()
            gam_client.GetService.return_value.getCustomTargetingValuesByStatement.side_effect = lambda statement: (
                SimpleNamespace(results=[SimpleNamespace(id=102 if "'female'" in statement["query"] else 101)])
            )
            adapter.targeting_manager = GAMTargetingManager(
                self._tenant_id,
                gam_client=gam_client,
                targeting_config={"custom_targeting_keys": {"CxSegments": "100"}},
            )
            previous = adapter.targeting_manager.build_targeting(Targeting.model_validate(config["targeting_overlay"]))
            self.gam_line_item["targeting"]["geoTargeting"] = {
                **previous["geoTargeting"],
                "excludedLocations": previous["geoTargeting"]["excludedLocations"] + [{"id": "2840"}],
            }

            def without_types(value: Any) -> Any:
                if isinstance(value, dict):
                    return {key: without_types(child) for key, child in value.items() if key != "xsi_type"}
                if isinstance(value, list):
                    return [without_types(child) for child in value]
                return value

            self.gam_line_item["targeting"]["customTargeting"] = {
                "logicalOperator": "AND",
                "children": [
                    {"keyId": 200, "operator": "IS_NOT", "valueIds": [201]},
                    without_types(previous["customTargeting"]),
                ],
            }
        self.mock["adapter"].return_value = adapter

from datetime import UTC, datetime, timedelta
from typing import Any

from adcp.types import DeliveryForecast

from src.adapters.gam.frequency import build_frequency_caps
from src.adapters.gam.managers.targeting import build_daypart_targeting
from src.adapters.gam.pricing_compatibility import PricingCompatibility
from src.core.schemas.pricing import CpmPricingOption, VcpmPricingOption
from src.core.schemas.product import PackageForecastInput
from src.services.targeting_capabilities import validate_selectable_custom_targeting

DEFAULT_FORECAST_DURATION_DAYS = 30
DEFAULT_FORECAST_TTL_HOURS = 6
FORECAST_LINE_ITEM_TYPE = "STANDARD"
FORECAST_LINE_ITEM_PRIORITY = 8


def build_package_forecast_line_item(
    product: Any,
    package: PackageForecastInput,
    pricing: CpmPricingOption | VcpmPricingOption,
    *,
    targeting_manager: Any = None,
) -> dict[str, Any]:
    if not package.start_time or not package.end_time or package.end_time <= package.start_time:
        raise ValueError("Exact start_time and end_time with end after start are required.")
    if not pricing.fixed_price or pricing.fixed_price <= 0:
        raise ValueError("Package forecasting requires a positive fixed CPM or vCPM price.")
    template = getattr(product, "targeting_template", None) or {}
    if any(value for name, value in template.items() if name != "selectable_key_value_pairs"):
        raise ValueError("Products with targeting templates require a forecast provider that resolves their defaults.")
    config = product.effective_implementation_config
    line_item = build_forecast_line_item(product, currency=pricing.currency, start_time=package.start_time)
    line_item["lineItemType"] = PricingCompatibility.select_line_item_type(
        pricing.pricing_model, getattr(product, "delivery_type", None) == "guaranteed"
    )
    line_item["priority"] = PricingCompatibility.get_default_priority(line_item["lineItemType"])
    line_item["costType"] = PricingCompatibility.get_gam_cost_type(pricing.pricing_model)
    violations = validate_selectable_custom_targeting(product, package.targeting_overlay)
    if violations:
        raise ValueError("; ".join(violations))
    line_item["targeting"].update(_package_targeting(config, package, targeting_manager))
    caps = build_frequency_caps(
        config.get("frequency_caps"),
        package.targeting_overlay.frequency_cap if package.targeting_overlay else None,
        for_forecast=True,
    )
    if caps:
        line_item["frequencyCaps"] = caps
    line_item["costPerUnit"]["microAmount"] = int(pricing.fixed_price * 1_000_000)
    goal = package.impressions if package.impressions is not None else package.budget * 1000 / pricing.fixed_price
    if goal <= 0 or int(goal) <= 0:
        raise ValueError("The package must resolve to a positive impression goal.")
    line_item["primaryGoal"] = {
        "goalType": "LIFETIME",
        "unitType": "VIEWABLE_IMPRESSIONS" if pricing.pricing_model == "vcpm" else "IMPRESSIONS",
        "units": int(goal),
    }
    for boundary, value in (("startDateTime", package.start_time), ("endDateTime", package.end_time)):
        line_item[boundary] = _to_gam_datetime(value.astimezone(UTC), "UTC")
    return line_item


def _package_targeting(config: dict[str, Any], package: PackageForecastInput, manager: Any) -> dict[str, Any]:
    targeting = _package_overlay_targeting(package, manager)
    custom_groups = []
    for field in ("custom_targeting", "custom_targeting_keys"):
        if config.get(field):
            if manager is None:
                raise ValueError("Product custom targeting is unavailable.")
            criteria = manager.build_product_custom_targeting(config[field])
            if not criteria:
                raise ValueError("Product custom targeting did not resolve to GAM criteria.")
            custom_groups.append(criteria)
    if targeting.get("customTargeting"):
        custom_groups.append(targeting["customTargeting"])
    if custom_groups:
        targeting["customTargeting"] = (
            custom_groups[0]
            if len(custom_groups) == 1
            else {"xsi_type": "CustomCriteriaSet", "logicalOperator": "AND", "children": custom_groups}
        )
    if config.get("excluded_ad_unit_ids"):
        targeting["inventoryTargeting"] = {
            **_build_inventory_targeting(config).get("inventoryTargeting", {}),
            "excludedAdUnits": [{"adUnitId": str(unit_id)} for unit_id in config["excluded_ad_unit_ids"]],
        }
    return targeting


def _package_overlay_targeting(package: PackageForecastInput, manager: Any) -> dict[str, Any]:
    overlay = package.targeting_overlay
    if overlay is None:
        return {}
    supplied = {name for name in overlay.model_fields_set if getattr(overlay, name) is not None}
    if supplied - {"geo_countries", "geo_countries_exclude", "custom", "daypart_targets", "frequency_cap"}:
        raise ValueError(
            "Exact package overlays support countries, GAM key/value targeting, dayparts and frequency caps."
        )
    if overlay.custom:
        gam = overlay.custom.get("gam")
        if (
            set(overlay.custom) != {"gam"}
            or not isinstance(gam, dict)
            or len(gam) != 1
            or set(gam) - {"key_values", "key_value_pairs"}
            or not all(isinstance(pairs, dict) for pairs in gam.values())
        ):
            raise ValueError("Exact package custom overlays require GAM key/value targeting.")
    if not supplied & {"geo_countries", "geo_countries_exclude", "custom"}:
        dayparts = build_daypart_targeting(overlay.daypart_targets)
        return {"dayPartTargeting": dayparts} if dayparts else {}
    if manager is None:
        raise ValueError("Geographic targeting is unavailable.")
    for country in [*(overlay.geo_countries or []), *(overlay.geo_countries_exclude or [])]:
        if country.root not in manager.geo_country_map:
            raise ValueError("The requested country is missing from GAM's geographic mapping.")
    return manager.build_targeting(overlay)


def fetch_product_availability_forecast(
    gam_client_manager: Any,
    product: Any,
    *,
    currency: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    requested_at = now or datetime.now(UTC)
    service = gam_client_manager.get_service("ForecastService")
    line_item = build_forecast_line_item(product, currency=currency, start_time=requested_at)
    options = {"includeTargetingCriteriaBreakdown": False, "includeContendingLineItems": False}
    gam_forecast = service.getAvailabilityForecast({"lineItem": line_item}, options)
    forecast = map_availability_forecast_to_adcp(
        gam_forecast,
        currency=currency,
        product_id=product.product_id,
        generated_at=requested_at,
        valid_until=requested_at + timedelta(hours=DEFAULT_FORECAST_TTL_HOURS),
    )
    if line_item["costType"] == "VCPM":
        forecast["ext"]["gam_unit_type"] = line_item["primaryGoal"]["unitType"]
    return forecast


def refresh_cached_product_forecast(
    gam_client_manager: Any,
    *,
    tenant_id: str,
    product_id: str,
    currency: str,
    now: datetime | None = None,
    uow_factory: Any | None = None,
) -> dict[str, Any]:
    if uow_factory is None:
        from src.core.database.repositories.uow import ProductUoW

        uow_factory = ProductUoW

    with uow_factory(tenant_id) as uow:
        products = uow.products
        if products is None:
            raise RuntimeError("Product repository was not initialized")
        product = products.get_by_id(product_id)
        if product is None:
            raise ValueError(f"Product {product_id!r} not found for tenant {tenant_id!r}")
        forecast = fetch_product_availability_forecast(gam_client_manager, product, currency=currency, now=now)
        products.update_fields(product_id, forecast=forecast)
        return forecast


def build_forecast_line_item(
    product: Any,
    *,
    currency: str,
    start_time: datetime,
    duration_days: int = DEFAULT_FORECAST_DURATION_DAYS,
) -> dict[str, Any]:
    config = product.effective_implementation_config
    end_time = start_time + timedelta(days=duration_days)
    targeting = _build_inventory_targeting(config)
    line_item = {
        "name": f"{duration_days}d Availability Forecast - {product.name}",
        "targeting": targeting,
        "creativePlaceholders": _build_creative_placeholders(config),
        "lineItemType": FORECAST_LINE_ITEM_TYPE,
        "priority": FORECAST_LINE_ITEM_PRIORITY,
        "costType": "VCPM" if config.get("cost_type") == "VCPM" else "CPM",
        "costPerUnit": {"currencyCode": currency, "microAmount": 0},
        "primaryGoal": {
            "goalType": "LIFETIME",
            "unitType": "VIEWABLE_IMPRESSIONS"
            if config.get("cost_type") == "VCPM"
            else config.get("primary_goal_unit_type", "IMPRESSIONS"),
            "units": config.get("forecast_goal_units", 1),
        },
        "startDateTime": _to_gam_datetime(start_time, config.get("time_zone", "America/New_York")),
        "endDateTime": _to_gam_datetime(end_time, config.get("time_zone", "America/New_York")),
    }
    caps = build_frequency_caps(config.get("frequency_caps"), for_forecast=True)
    if caps:
        line_item["frequencyCaps"] = caps
    return line_item


def _build_inventory_targeting(config: dict[str, Any]) -> dict[str, Any]:
    inventory_targeting: dict[str, Any] = {}
    targeted_ad_unit_ids = config.get("targeted_ad_unit_ids") or []
    targeted_placement_ids = config.get("targeted_placement_ids") or []
    include_descendants = config.get("include_descendants", True)

    if targeted_ad_unit_ids:
        inventory_targeting["targetedAdUnits"] = [
            {"adUnitId": ad_unit_id, "includeDescendants": include_descendants} for ad_unit_id in targeted_ad_unit_ids
        ]
    if targeted_placement_ids:
        inventory_targeting["targetedPlacementIds"] = [int(placement_id) for placement_id in targeted_placement_ids]
    return {"inventoryTargeting": inventory_targeting} if inventory_targeting else {}


def _build_creative_placeholders(config: dict[str, Any]) -> list[dict[str, Any]]:
    placeholders = config.get("creative_placeholders") or [{"width": 300, "height": 250, "expected_creative_count": 1}]
    return [
        {
            "size": {
                "width": int(placeholder["width"]),
                "height": int(placeholder["height"]),
                "isAspectRatio": bool(placeholder.get("is_aspect_ratio", False)),
            },
            "expectedCreativeCount": int(placeholder.get("expected_creative_count", 1)),
        }
        for placeholder in placeholders
    ]


def _to_gam_datetime(value: datetime, time_zone: str) -> dict[str, Any]:
    return {
        "date": {"year": value.year, "month": value.month, "day": value.day},
        "hour": value.hour,
        "minute": value.minute,
        "second": value.second,
        "timeZoneId": time_zone,
    }


def map_availability_forecast_to_adcp(
    gam_forecast: dict[str, Any],
    *,
    currency: str,
    product_id: str,
    generated_at: datetime,
    valid_until: datetime,
    duration_days: int = DEFAULT_FORECAST_DURATION_DAYS,
) -> dict[str, Any]:
    forecast_end = generated_at + timedelta(days=duration_days)
    forecast = {
        "forecast_range_unit": "availability",
        "method": "modeled",
        "currency": currency,
        "generated_at": _to_wire_datetime(generated_at),
        "valid_until": _to_wire_datetime(valid_until),
        "ext": {
            "forecast_period": {
                "duration_days": duration_days,
                "start": _to_wire_datetime(generated_at),
                "end": _to_wire_datetime(forecast_end),
            }
        },
        "points": [
            {
                "product_id": product_id,
                "metrics": {
                    "impressions": {
                        "low": float(_get_gam_value(gam_forecast, "availableUnits")),
                        "mid": float(_get_gam_value(gam_forecast, "matchedUnits")),
                        "high": float(_get_gam_value(gam_forecast, "possibleUnits")),
                    }
                },
            }
        ],
    }
    DeliveryForecast.model_validate(forecast)
    return forecast


def _to_wire_datetime(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _get_gam_value(gam_forecast: Any, field_name: str) -> Any:
    if isinstance(gam_forecast, dict):
        return gam_forecast[field_name]
    return getattr(gam_forecast, field_name)

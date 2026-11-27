from dataclasses import asdict
from typing import Any

from src.adapters.gam.client import GAMClientManager
from src.adapters.gam.creative_templates import CustomCreativeTemplate, list_custom_templates
from src.adapters.gam.template_format_ids import CONFIG_KEY, FORMAT_PREFIX, template_asset_id
from src.core.database.models import AdapterConfig
from src.core.database.repositories.adapter_config import AdapterConfigRepository
from src.core.database.repositories.product import ProductRepository
from src.core.schemas import Format


class GAMTemplateConfigurationError(ValueError):
    """Report a template selection that the tenant cannot use."""


def load_catalog(config: AdapterConfig | None) -> tuple[str, list[CustomCreativeTemplate]]:
    if not config or config.adapter_type != "google_ad_manager" or not config.gam_network_code:
        raise GAMTemplateConfigurationError("Connect this tenant to Google Ad Manager to select creative templates.")
    client = GAMClientManager(AdapterConfigRepository.get_gam_config(config), config.gam_network_code)
    return config.gam_network_code, list_custom_templates(client)


def apply_template_selection(
    config: dict[str, Any], adapter_configs: AdapterConfigRepository, selected_ids: list[str]
) -> None:
    """Update the product selection without dropping it when the picker does not submit."""
    selected_ids = list(dict.fromkeys(selected_ids))
    if not selected_ids:
        config.pop(CONFIG_KEY, None)
        return
    network_code, templates = load_catalog(adapter_configs.find_by_tenant())
    by_id = {template.id: template for template in templates}
    if not set(selected_ids).issubset(by_id):
        raise GAMTemplateConfigurationError("Select active custom creative templates from this tenant's GAM network.")
    config[CONFIG_KEY] = [{**asdict(by_id[template_id]), "network_code": network_code} for template_id in selected_ids]


def template_placeholder(ref: dict[str, Any], template: dict[str, Any]) -> dict[str, Any]:
    return {
        "size": {"width": ref["width"], "height": ref["height"], "isAspectRatio": False},
        "creativeSizeType": "INTERSTITIAL" if template["out_of_page"] else "PIXEL",
        "expectedCreativeCount": 1,
    }


def product_template_formats(product: Any) -> list[Format]:
    templates = {
        f"{FORMAT_PREFIX}{item['network_code']}_{item['id']}": item
        for item in (product.implementation_config or {}).get(CONFIG_KEY, [])
    }
    if not templates:
        return []
    formats = []
    for ref in product.effective_format_ids or []:
        template = templates.get(ref["id"].rsplit("_", 1)[0])
        if template is None or not ref.get("width") or not ref.get("height"):
            continue
        assets = [
            {
                "asset_id": template_asset_id(variable["name"]),
                "asset_role": variable["label"],
                "asset_type": "url" if variable["kind"] in ("url", "asset") else "text",
                "required": variable["required"],
            }
            for variable in template["variables"]
        ]
        if template.get("requires_destination_url"):
            assets.append(
                {"asset_id": "destination_url", "asset_role": "Landing page", "asset_type": "url", "required": True}
            )
        formats.append(
            Format.model_validate(
                {
                    "format_id": ref,
                    "name": f"{template['name']} ({ref['width']}x{ref['height']})",
                    "renders": [{"role": "primary", "dimensions": {"width": ref["width"], "height": ref["height"]}}],
                    "assets": assets,
                    "category": "custom",
                    "is_standard": False,
                    "platform_config": {
                        "gam": {"template": template, "placeholder": template_placeholder(ref, template)}
                    },
                }
            )
        )
    return formats


def list_product_template_formats(tenant_id: str, product_id: str | None = None) -> list[Format]:
    from src.core.database.repositories.uow import ProductUoW

    with ProductUoW(tenant_id) as uow:
        assert uow.products is not None
        return template_formats_from_products(uow.products, product_id)


def template_formats_from_products(products: ProductRepository, product_id: str | None = None) -> list[Format]:
    from src.core.format_resolver import format_identity

    if product_id is not None:
        product = products.get_by_id(product_id)
        return product_template_formats(product) if product is not None else []
    formats = {}
    for product in products.list_all_with_inventory():
        for fmt in product_template_formats(product):
            formats[format_identity(fmt.format_id)] = fmt
    return list(formats.values())

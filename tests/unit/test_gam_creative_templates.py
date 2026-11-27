from types import SimpleNamespace

from googleads import ad_manager


def test_product_formats_keep_same_size_templates_distinct():
    from src.adapters.gam.template_format_ids import product_template_refs

    templates = [
        {"id": "22", "network_code": "123", "out_of_page": False, "native_eligible": False},
        {"id": "23", "network_code": "123", "out_of_page": False, "native_eligible": True},
        {"id": "24", "network_code": "123", "out_of_page": True, "native_eligible": False},
    ]
    refs = product_template_refs(
        "https://publisher.example",
        templates,
        [{"id": "display", "width": 300, "height": 250}, {"id": "display_728x90"}, {"id": "video_640x480"}],
    )
    assert [(item["id"], item["width"], item["height"]) for item in refs] == [
        ("gam_template_123_22_300x250", 300, 250),
        ("gam_template_123_22_728x90", 728, 90),
        ("gam_template_123_23_300x250", 300, 250),
        ("gam_template_123_23_728x90", 728, 90),
        ("gam_template_123_24_1x1", 1, 1),
    ]


def test_catalog_loads_every_page_and_returns_only_active_custom_templates():
    from src.adapters.gam.creative_templates import list_custom_templates

    class TemplateService:
        def getCreativeTemplatesByStatement(self, statement):
            page = int(statement["query"].split("OFFSET ")[1])
            rows = [
                SimpleNamespace(id=11, name="Built-in", status="ACTIVE", type="SYSTEM_DEFINED"),
                SimpleNamespace(
                    id=22,
                    name="Homepage takeover",
                    status="ACTIVE",
                    type="USER_DEFINED",
                    isInterstitial=True,
                    isNativeEligible=False,
                    variables=[
                        SimpleNamespace(
                            uniqueName="hero",
                            label="Hero",
                            isRequired=True,
                            _xsd_type=SimpleNamespace(name="AssetCreativeTemplateVariable"),
                        )
                    ],
                ),
            ]
            return SimpleNamespace(totalResultSetSize=len(rows), results=rows[page : page + 1])

    client = SimpleNamespace(
        get_service=lambda _: TemplateService(),
        get_statement_builder=lambda: ad_manager.StatementBuilder(),
    )
    templates = list_custom_templates(client)
    assert [(item.id, item.name, item.out_of_page) for item in templates] == [("22", "Homepage takeover", True)]
    assert [(v.name, v.kind, v.required) for v in templates[0].variables] == [("hero", "asset", True)]


def test_profile_template_format_disappears_when_gam_network_changes():
    from src.core.database.models import AdapterConfig, InventoryProfile, Product, Tenant
    from src.services.gam_creative_templates import product_template_formats

    adapter = AdapterConfig(adapter_type="google_ad_manager", gam_network_code="123")
    product = Product(
        tenant=Tenant(virtual_host="publisher.example", adapter_config=adapter),
        inventory_profile_id="profile",
        inventory_profile=InventoryProfile(
            format_ids=[
                {
                    "agent_url": "https://creative.adcontextprotocol.org",
                    "id": "display_image",
                    "width": 300,
                    "height": 250,
                }
            ]
        ),
        implementation_config={
            "gam_custom_creative_templates": [
                {
                    "id": "22",
                    "name": "Hero",
                    "network_code": "123",
                    "out_of_page": False,
                    "requires_destination_url": True,
                    "variables": [{"name": "hero", "label": "Hero image", "kind": "asset", "required": True}],
                }
            ]
        },
    )

    (fmt,) = product_template_formats(product)
    assert fmt.format_id.id == "gam_template_123_22_300x250"
    assert fmt.get_primary_dimensions() == (300, 250)
    assert fmt.assets is not None
    assert [(asset.asset_id, asset.asset_type, asset.required) for asset in fmt.assets] == [
        ("gam_6865726f", "url", True),
        ("destination_url", "url", True),
    ]

    adapter.gam_network_code = "456"
    assert product_template_formats(product) == []

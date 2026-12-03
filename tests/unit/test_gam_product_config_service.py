from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from src.adapters.gam.managers.orders import GAMOrdersManager
from src.adapters.gam.product_targeting import load_targeting_options
from src.services.gam_product_config_service import GAMProductConfigService


def test_gam_device_category_picker_round_trips_to_soap() -> None:
    class Downloader:
        def DownloadPqlResultToList(self, query):
            assert query == "SELECT Id, DeviceCategoryName FROM Device_Category"
            return [["Id", "DeviceCategoryName"], [91, "Tablet"], [82, "Desktop"]]

    class Client:
        def get_service(self, name):
            assert name == "LineItemService"
            return self

        def createLineItems(self, line_items):
            [line_item] = line_items
            assert line_item["targeting"] == {
                "technologyTargeting": {
                    "deviceCategoryTargeting": {
                        "targetedDeviceCategories": [{"xsi_type": "DeviceCategory", "id": 82}],
                        "excludedDeviceCategories": [{"xsi_type": "DeviceCategory", "id": 91}],
                    }
                },
                "inventoryTargeting": {"targetedPlacementIds": [12]},
                "geoTargeting": {"targetedLocations": [{"id": 2440}]},
            }
            return [{"id": 123}]

    options = load_targeting_options(Downloader())
    assert options == {"device_category": {82: "Desktop", 91: "Tablet"}}
    config = GAMProductConfigService.apply_targeting_selection(
        {"targeted_placement_ids": ["12"]},
        {"gam_targeting:device_category:82": "include", "gam_targeting:device_category:91": "exclude"},
        options,
    )
    package = SimpleNamespace(
        name="Display", package_id="package", format_ids=[], creative_ids=[], impressions=1000, targeting_overlay=None
    )
    start = datetime(2026, 12, 4, tzinfo=UTC)
    manager = GAMOrdersManager(Client(), advertiser_id="1", trafficker_id="2")
    assert manager.create_line_items(
        "10",
        [package],
        start,
        start + timedelta(days=1),
        {"package": {"implementation_config": config}},
        package_pricing_info={"package": {"pricing_model": "cpm", "rate": 5, "currency": "USD", "is_fixed": True}},
        package_targeting={"package": {"geoTargeting": {"targetedLocations": [{"id": 2440}]}}},
    ) == ["123"]


def test_gam_targeting_picker_clears_only_the_available_dimension() -> None:
    config = {"gam_targeting": {"device_category": {"include": [82]}, "another_dimension": {"exclude": [1]}}}
    assert GAMProductConfigService.apply_targeting_selection(config, {}, {}) == config
    assert GAMProductConfigService.apply_targeting_selection(
        config, {"gam_targeting:device_category:82": "any"}, {"device_category": {82: "Desktop"}}
    ) == {"gam_targeting": {"another_dimension": {"exclude": [1]}}}


@pytest.mark.parametrize("field,value", [("device_category:83", "include"), ("device_category:82", "invalid")])
def test_gam_targeting_picker_rejects_invalid_selections(field: str, value: str) -> None:
    with pytest.raises(ValueError, match="Device category"):
        GAMProductConfigService.apply_targeting_selection(
            {}, {f"gam_targeting:{field}": value}, {"device_category": {82: "Desktop"}}
        )


def test_clear_empty_inventory_targeting_preserves_placement_and_omitted_fields() -> None:
    config = {"targeted_ad_unit_ids": ["21718154670", "21718112186"], "targeted_placement_ids": ["29076148"]}
    assert GAMProductConfigService.clear_empty_inventory_targeting(
        config, {"targeted_ad_unit_ids": "  ", "targeted_placement_ids": "29076148"}
    ) == {"targeted_placement_ids": ["29076148"]}
    assert GAMProductConfigService.clear_empty_inventory_targeting(config, {}) == config
    assert (
        GAMProductConfigService.clear_empty_inventory_targeting(
            config, {"targeted_ad_unit_ids": "", "targeted_placement_ids": ""}
        )
        == {}
    )


def test_default_config_preserves_declared_format_dimensions() -> None:
    formats = [
        {"id": "display_image", "width": 1200, "height": 300},
        {"id": "display_html", "width": 1200, "height": 300},
        {"id": "display_image", "width": 1200, "height": 400},
        {"id": "display_image", "width": 728, "height": 90},
        {"id": "display_js", "width": 1, "height": 1},
    ]
    config = GAMProductConfigService.generate_default_config("guaranteed", formats, pricing_model="vcpm")
    assert config["creative_placeholders"] == [
        {"width": width, "height": height, "expected_creative_count": 1, "is_native": False}
        for width, height in [(1200, 300), (1200, 400), (728, 90), (1, 1)]
    ]


def test_non_guaranteed_default_config_uses_price_priority_default_priority() -> None:
    config = GAMProductConfigService.generate_default_config("non_guaranteed")

    assert config["line_item_type"] == "PRICE_PRIORITY"
    assert config["priority"] == 12


def test_default_config_accepts_legacy_and_dimensionless_formats() -> None:
    config = GAMProductConfigService.generate_default_config(
        "guaranteed",
        ["display_728x90", {"format_id": "display_300x250"}, {"id": "video_standard"}, {"id": "native_standard"}],
    )
    assert config["creative_placeholders"] == [
        {"width": 728, "height": 90, "expected_creative_count": 1, "is_native": False},
        {"width": 300, "height": 250, "expected_creative_count": 1, "is_native": False},
        {"width": 640, "height": 480, "expected_creative_count": 1, "is_native": False},
        {"width": 1, "height": 1, "expected_creative_count": 1, "is_native": True},
    ]


def test_vcpm_default_config_uses_standard_line_item() -> None:
    config = GAMProductConfigService.generate_default_config("non_guaranteed", pricing_model="vcpm")

    assert config["line_item_type"] == "STANDARD"
    assert config["priority"] == 8
    assert config["primary_goal_type"] == "LIFETIME"
    assert config["delivery_rate_type"] == "EVENLY"


def test_vcpm_effective_line_item_type_overrides_stale_config() -> None:
    line_item_type = GAMProductConfigService.get_effective_line_item_type(
        {"line_item_type": "PRICE_PRIORITY"},
        [{"pricing_model": "vcpm", "is_fixed": False}],
    )

    assert line_item_type == "STANDARD"


def test_effective_line_item_type_uses_stored_config_for_non_vcpm() -> None:
    line_item_type = GAMProductConfigService.get_effective_line_item_type(
        {"line_item_type": "PRICE_PRIORITY"},
        [{"pricing_model": "cpm", "is_fixed": False}],
    )

    assert line_item_type == "PRICE_PRIORITY"

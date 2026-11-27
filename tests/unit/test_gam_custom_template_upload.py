from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from adcp.types.generated_poc.core.assets.asset_union import AssetVariant

from src.adapters.gam.custom_template_payload import TemplateAssetError, parse_template_assets
from src.adapters.gam.managers.creatives import GAMCreativesManager
from src.adapters.gam.template_format_ids import template_asset_id
from src.core.security.outbound_http import CounterpartyUrl

PACKAGE = "pkg_prod_example_buy_1"


@pytest.fixture
def template_upload():
    client = Mock()
    client.network_code = "1234"
    services = {
        "NetworkService": Mock(),
        "CreativeService": Mock(),
        "LineItemCreativeAssociationService": Mock(),
        "LineItemService": Mock(),
    }
    client.get_service.side_effect = services.__getitem__
    services["NetworkService"].getCurrentNetwork.return_value = SimpleNamespace(networkCode="1234")
    services["CreativeService"].createCreatives.return_value = [{"id": 789}]
    manager = GAMCreativesManager(client, "456")
    manager._get_line_item_info = Mock(
        return_value=(
            {"prod_example": "321"},
            {"prod_example": [{"size": {"width": 300, "height": 250}}]},
        )
    )
    asset = {
        "creative_id": "creative-1",
        "name": "Custom display creative",
        "width": 300,
        "height": 250,
        "package_assignments": [PACKAGE],
        "gam_custom_template": {
            "id": "4567",
            "name": "Example template",
            "out_of_page": False,
            "native_eligible": True,
            "network_code": "1234",
            "variables": [
                {"name": name, "label": name, "kind": kind, "required": required}
                for name, kind, required in [
                    ("Überschrift", "text", True),
                    ("Color", "list", True),
                    ("Quantity", "number", True),
                    ("InfoURL", "url", True),
                    ("Logo", "asset", True),
                    ("Optional", "text", False),
                ]
            ],
        },
        "template_assets": {
            template_asset_id("Überschrift"): {"asset_type": "text", "content": "Hello"},
            template_asset_id("Color"): {"asset_type": "text", "content": "blue"},
            template_asset_id("Quantity"): {"asset_type": "text", "content": "-42"},
            template_asset_id("InfoURL"): {"asset_type": "url", "url": "https://example.com/info"},
            template_asset_id("Logo"): {"asset_type": "url", "url": "https://example.com/assets/logo.png?token=sample"},
            "destination_url": {"asset_type": "url", "url": "https://example.com/landing"},
        },
    }
    return manager, services, asset


def test_custom_template_creates_typed_soap_payload_and_association(template_upload, monkeypatch):
    manager, services, asset = template_upload
    download = Mock(return_value=SimpleNamespace(http_status=200, content=b"\x89PNG"))
    monkeypatch.setattr("src.core.security.outbound_http.send", download)

    [result] = manager.add_creative_assets("1", [asset], datetime(2026, 11, 26))

    assert result.status == "approved"
    services["NetworkService"].getCurrentNetwork.assert_called_once_with()
    download.assert_called_once_with(
        "https://example.com/assets/logo.png?token=sample",
        method="GET",
        timeout=5.0,
        max_attempts=1,
        provenance=CounterpartyUrl(),
    )
    services["CreativeService"].createCreatives.assert_called_once_with(
        [
            {
                "xsi_type": "TemplateCreative",
                "name": "Custom display creative",
                "advertiserId": "456",
                "creativeTemplateId": 4567,
                "size": {"width": 300, "height": 250},
                "destinationUrl": "https://example.com/landing",
                "creativeTemplateVariableValues": [
                    {
                        "xsi_type": "StringCreativeTemplateVariableValue",
                        "uniqueName": "Überschrift",
                        "value": "Hello",
                    },
                    {"xsi_type": "StringCreativeTemplateVariableValue", "uniqueName": "Color", "value": "blue"},
                    {"xsi_type": "LongCreativeTemplateVariableValue", "uniqueName": "Quantity", "value": -42},
                    {
                        "xsi_type": "UrlCreativeTemplateVariableValue",
                        "uniqueName": "InfoURL",
                        "value": "https://example.com/info",
                    },
                    {
                        "xsi_type": "AssetCreativeTemplateVariableValue",
                        "uniqueName": "Logo",
                        "asset": {"fileName": "logo.png", "assetByteArray": b"\x89PNG"},
                    },
                ],
            }
        ]
    )
    services["LineItemCreativeAssociationService"].createLineItemCreativeAssociations.assert_called_once_with(
        [{"creativeId": 789, "lineItemId": "321"}]
    )


def test_custom_template_rejects_live_network_mismatch_before_download(template_upload, monkeypatch):
    manager, services, asset = template_upload
    asset["package_assignments"] = [{"package_id": PACKAGE, "weight": 50}]
    services["NetworkService"].getCurrentNetwork.return_value.networkCode = "9999"
    download = Mock()
    monkeypatch.setattr("src.core.security.outbound_http.send", download)

    [result] = manager.add_creative_assets("1", [asset], datetime(2026, 11, 26))

    assert result.status == "failed"
    assert "network" in result.message
    download.assert_not_called()
    services["CreativeService"].createCreatives.assert_not_called()
    services["LineItemCreativeAssociationService"].createLineItemCreativeAssociations.assert_not_called()
    services["LineItemService"].updateLineItems.assert_not_called()


@pytest.mark.parametrize(
    ("name", "replacement", "message"),
    [
        ("Überschrift", None, "required"),
        ("Quantity", {"asset_type": "text", "content": "9223372036854775808"}, "signed 64-bit"),
        ("Quantity", {"asset_type": "text", "content": "1.5"}, "signed 64-bit"),
        ("Color", {"asset_type": "text", "content": "red"}, "choices"),
        ("Logo", {"asset_type": "image", "url": "https://example.com/logo.png"}, "url asset"),
        ("destination_url", None, "destination URL is required"),
    ],
)
def test_pure_parser_rejects_invalid_assets(template_upload, name, replacement, message):
    _, _, asset = template_upload
    template = asset["gam_custom_template"]
    template["requires_destination_url"] = True
    next(variable for variable in template["variables"] if variable["name"] == "Color")["choices"] = ["blue"]
    assets = asset["template_assets"]
    asset_id = name if name == "destination_url" else template_asset_id(name)
    if replacement is None:
        del assets[asset_id]
    else:
        assets[asset_id] = replacement

    with pytest.raises(TemplateAssetError, match=message) as exc_info:
        parse_template_assets(template, assets)

    assert exc_info.value.asset_id == asset_id


def test_pure_parser_accepts_root_models_without_downloading(template_upload, monkeypatch):
    _, _, asset = template_upload
    root_assets = {key: AssetVariant.model_validate(value) for key, value in asset["template_assets"].items()}
    download = Mock()
    monkeypatch.setattr("src.core.security.outbound_http.send", download)

    result = parse_template_assets(asset["gam_custom_template"], root_assets)

    assert next(value.value for value in result.values if value.unique_name == "Quantity") == -42
    assert result.destination_url == "https://example.com/landing"
    download.assert_not_called()


@pytest.mark.parametrize(
    ("status", "content", "message"),
    [(302, b"redirect", "nonempty file"), (200, b"X" * (10 * 1024 * 1024 + 1), "size limit")],
)
def test_rejected_file_cannot_create_template(template_upload, monkeypatch, status, content, message):
    manager, services, asset = template_upload
    download = Mock(return_value=SimpleNamespace(http_status=status, content=content))
    monkeypatch.setattr("src.core.security.outbound_http.send", download)

    [result] = manager.add_creative_assets("1", [asset], datetime(2026, 11, 26))

    assert result.status == "failed"
    assert template_asset_id("Logo") in result.message
    assert message in result.message
    services["CreativeService"].createCreatives.assert_not_called()

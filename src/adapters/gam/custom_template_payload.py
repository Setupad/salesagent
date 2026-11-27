"""Translate selected GAM templates and buyer assets into SOAP payloads."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlsplit

from pydantic import RootModel

from src.adapters.gam.template_format_ids import template_asset_id
from src.core.security import outbound_http

DESTINATION_ASSET_ID = "destination_url"
_SOAP_VALUE_TYPES = {
    "text": "StringCreativeTemplateVariableValue",
    "list": "StringCreativeTemplateVariableValue",
    "number": "LongCreativeTemplateVariableValue",
    "url": "UrlCreativeTemplateVariableValue",
    "asset": "AssetCreativeTemplateVariableValue",
}
_MAX_TOTAL_FILE_BYTES = 10 * 1024 * 1024


class TemplateAssetError(ValueError):
    """Identify a buyer asset that cannot supply a template value."""

    def __init__(self, asset_id: str | None, message: str):
        super().__init__(message)
        self.asset_id = asset_id


@dataclass(frozen=True)
class TemplateValue:
    asset_id: str
    unique_name: str
    kind: str
    value: str | int


@dataclass(frozen=True)
class ParsedTemplateAssets:
    values: tuple[TemplateValue, ...]
    destination_url: str | None


def _read(asset: object, field: str) -> object:
    return asset.get(field) if isinstance(asset, Mapping) else getattr(asset, field, None)


def _asset_value(raw_asset: object, asset_id: str, kind: str) -> str:
    asset = raw_asset.root if isinstance(raw_asset, RootModel) else raw_asset
    asset_type, field = ("url", "url") if kind in {"url", "asset"} else ("text", "content")
    value = _read(asset, field)
    if _read(asset, "asset_type") != asset_type or not isinstance(value, str) or not value.strip():
        raise TemplateAssetError(asset_id, f"Template expects a {asset_type} asset with a nonempty {field}.")
    if kind == "url":
        # GAM expects web URLs. The gateway checks file URLs when it fetches them.
        try:
            parts = urlsplit(value)
            valid = parts.scheme in {"http", "https"} and parts.hostname and not any(c.isspace() for c in value)
        except ValueError:
            valid = False
        if not valid:
            raise TemplateAssetError(asset_id, "Template expects an absolute HTTP or HTTPS URL.")
    return value


def _long_value(value: str, asset_id: str) -> int:
    digits = value.lstrip("+-").lstrip("0") or "0"
    if re.fullmatch(r"[+-]?[0-9]+", value) and len(digits) <= 19:
        number = -int(digits) if value.startswith("-") else int(digits)
        if -(2**63) <= number < 2**63:
            return number
    raise TemplateAssetError(asset_id, "Template expects a signed 64-bit integer as decimal text.")


def _parse_variable(variable: Mapping[str, Any], assets: Mapping[str, Any]) -> TemplateValue | None:
    name = variable["name"]
    asset_id = template_asset_id(name)
    kind = variable["kind"]
    if kind not in _SOAP_VALUE_TYPES:
        raise TemplateAssetError(asset_id, "Template uses an unsupported GAM variable type.")
    if asset_id not in assets:
        if variable["required"]:
            raise TemplateAssetError(asset_id, "A required GAM template asset is missing.")
        return None

    value = _asset_value(assets[asset_id], asset_id, kind)
    if kind == "list" and (choices := variable.get("choices")) and value not in choices:
        raise TemplateAssetError(asset_id, "Text must match one of the GAM template choices.")
    return TemplateValue(asset_id, name, kind, _long_value(value, asset_id) if kind == "number" else value)


def parse_template_assets(template: Mapping[str, Any], assets: Mapping[str, Any]) -> ParsedTemplateAssets:
    """Validate SDK or stored assets without downloading files or contacting GAM."""
    if not isinstance(assets, Mapping):
        raise TemplateAssetError(None, "GAM template assets must be a mapping.")
    values = tuple(
        value for variable in template["variables"] if (value := _parse_variable(variable, assets)) is not None
    )
    destination = None
    if DESTINATION_ASSET_ID in assets:
        destination = _asset_value(assets[DESTINATION_ASSET_ID], DESTINATION_ASSET_ID, "url")
        if len(destination) > 1024:
            raise TemplateAssetError(DESTINATION_ASSET_ID, "Destination URL exceeds the GAM 1024-character limit.")
    elif template.get("requires_destination_url"):
        raise TemplateAssetError(DESTINATION_ASSET_ID, "A destination URL is required for this GAM template.")
    return ParsedTemplateAssets(values, destination)


def _download_asset(url: str, asset_id: str, remaining_bytes: int) -> dict[str, Any]:
    try:
        response = outbound_http.send(
            url, method="GET", timeout=5.0, max_attempts=1, provenance=outbound_http.CounterpartyUrl()
        )
    except outbound_http.OutboundError as exc:
        raise TemplateAssetError(asset_id, "Could not download the GAM template file.") from exc
    if response.http_status != 200 or not response.content:
        raise TemplateAssetError(asset_id, "GAM template file URL must return a nonempty file.")
    if len(response.content) > remaining_bytes:
        raise TemplateAssetError(asset_id, "GAM template files exceed the upload size limit.")
    path_segment = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    filename = re.sub(r"[^a-zA-Z0-9_.-]", "_", path_segment).strip(".")
    if not filename or len(filename) > 255:
        raise TemplateAssetError(asset_id, "GAM file URL must end in a valid file name.")
    return {"fileName": filename, "assetByteArray": response.content}


def build_template_creative(asset: Mapping[str, Any], advertiser_id: str) -> dict[str, Any]:
    """Build the GAM payload after the manager verifies the selected network."""
    template = asset["gam_custom_template"]
    width, height = asset.get("width"), asset.get("height")
    if type(width) is not int or type(height) is not int or width < 1 or height < 1:
        raise TemplateAssetError(None, "GAM template creatives require positive integer dimensions.")
    if template["out_of_page"] and (width, height) != (1, 1):
        raise TemplateAssetError(None, "Out-of-page GAM template creatives require 1x1 dimensions.")
    parsed = parse_template_assets(template, asset["template_assets"])
    variables: list[dict[str, Any]] = []
    remaining_bytes = _MAX_TOTAL_FILE_BYTES
    for variable in parsed.values:
        entry = {"xsi_type": _SOAP_VALUE_TYPES[variable.kind], "uniqueName": variable.unique_name}
        if variable.kind == "asset":
            file = _download_asset(str(variable.value), variable.asset_id, remaining_bytes)
            remaining_bytes -= len(file["assetByteArray"])
            variables.append({**entry, "asset": file})
        else:
            variables.append({**entry, "value": variable.value})
    creative = {
        "xsi_type": "TemplateCreative",
        "advertiserId": advertiser_id,
        "creativeTemplateId": int(template["id"]),
        "name": asset.get("name") or f"AdCP Creative {asset['creative_id']}",
        "size": {"width": width, "height": height},
        "creativeTemplateVariableValues": variables,
    }
    if parsed.destination_url is not None:
        creative["destinationUrl"] = parsed.destination_url
    return creative

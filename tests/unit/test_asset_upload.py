from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastmcp import Client
from pydantic import ValidationError

from src.core.exceptions import AdcpFailure
from src.core.resolved_identity import TransportProtocol
from src.core.tools._boundary import serve
from src.core.tools._wire import to_wire
from src.core.tools.registry import TOOLS
from tests.factories.principal import PrincipalFactory
from tests.helpers.envelope_assertions import assert_envelope_shape


@pytest.fixture
def configured_upload(monkeypatch):
    from src.core.config import IntegrationSettings
    from src.core.tools import asset_upload

    config = IntegrationSettings(
        r2_account_id="a" * 32,
        r2_access_key_id="test-key",
        r2_secret_access_key="test-secret",
        r2_delivery_url="https://assets.example.com",
    )
    monkeypatch.setattr(asset_upload, "_upload_settings", lambda: config)
    monkeypatch.setattr(asset_upload, "_recent_uploads", asset_upload.deque())
    return asset_upload


@pytest.mark.parametrize(("tenant_id", "ad_server"), [("first", "gam"), ("second", "mock")])
async def test_asset_upload_signs_an_immutable_public_image(monkeypatch, configured_upload, tenant_id, ad_server):
    from src.core import resolved_identity
    from src.core.main import mcp

    identity = PrincipalFactory.make_identity(tenant_id=tenant_id, ad_server=ad_server)

    def resolve(headers, *, require_valid_token, **kwargs):
        assert require_valid_token
        return identity

    monkeypatch.setattr(resolved_identity, "_resolve_identity", resolve)
    async with Client(mcp) as client:
        result = await client.call_tool("create_asset_upload", {"content_type": "image/png", "size_bytes": 413})

    wire = result.structured_content
    assert wire is not None
    upload = urlsplit(wire["upload_url"])
    delivery = urlsplit(wire["delivery_url"])
    query = parse_qs(upload.query)
    assert upload.hostname == f"{'a' * 32}.r2.cloudflarestorage.com"
    assert delivery.hostname == "assets.example.com"
    assert upload.path == f"/sales-agent{delivery.path}"
    assert delivery.path.startswith(f"/{tenant_id}/") and delivery.path.endswith(".png")
    assert not delivery.query
    assert query["X-Amz-Expires"] == ["600"]
    assert query["X-Amz-SignedHeaders"] == ["content-length;content-type;host;if-none-match"]
    signed_at = datetime.strptime(query["X-Amz-Date"][0], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    assert datetime.fromisoformat(wire["expires_at"]) == signed_at + timedelta(minutes=10)
    assert wire["upload_headers"] == {
        "Content-Length": "413",
        "Content-Type": "image/png",
        "If-None-Match": "*",
    }


@pytest.mark.parametrize("size_bytes", [0, 10 * 1024 * 1024 + 1])
def test_asset_upload_rejects_out_of_range_size(size_bytes):
    spec = TOOLS["create_asset_upload"]
    with pytest.raises(ValidationError, match="size_bytes"):
        spec.dto.model_validate({"content_type": "image/png", "size_bytes": size_bytes})


async def test_asset_upload_requires_credentials(monkeypatch, configured_upload):
    from src.core import resolved_identity

    tenant = PrincipalFactory.make_identity(tenant_id="first").tenant
    monkeypatch.setattr(resolved_identity, "_addressed_tenant", lambda headers: tenant)
    with pytest.raises(AdcpFailure) as failure:
        await serve("create_asset_upload", {"content_type": "image/png", "size_bytes": 413}, {}, TransportProtocol.MCP)

    assert_envelope_shape(to_wire(failure.value.response), "AUTH_MISSING", recovery="correctable")

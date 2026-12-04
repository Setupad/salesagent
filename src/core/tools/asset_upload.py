from __future__ import annotations

from collections import deque
from datetime import UTC, datetime, timedelta
from threading import Lock
from time import monotonic
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import uuid4

from adcp.types.generated_poc.core.version_envelope import AdcpVersionEnvelope
from botocore.auth import S3SigV4QueryAuth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials
from pydantic import Field

from src.core.config import IntegrationSettings, get_settings
from src.core.exceptions import AdCPConfigurationError, AdCPRateLimitError
from src.core.resolved_identity import ResolvedIdentity
from src.core.schemas._base import AdcpResponse, BuyerRequest

_TTL_SECONDS = 600
_WINDOW_SECONDS = 60
_UPLOADS_PER_WINDOW = 20
_recent_uploads: deque[float] = deque()
_upload_lock = Lock()


class CreateAssetUploadRequest(BuyerRequest, AdcpVersionEnvelope):
    content_type: Literal["image/jpeg", "image/png"]
    size_bytes: Annotated[int, Field(strict=True, gt=0, le=10 * 1024 * 1024)]


class CreateAssetUploadResponse(AdcpResponse):
    upload_url: str = Field(repr=False)
    upload_headers: dict[str, str]
    delivery_url: str
    expires_at: datetime


def _upload_settings() -> IntegrationSettings:
    return get_settings().integrations


def _reserve_upload() -> None:
    with _upload_lock:
        now = monotonic()
        while _recent_uploads and _recent_uploads[0] <= now - _WINDOW_SECONDS:
            _recent_uploads.popleft()
        if len(_recent_uploads) >= _UPLOADS_PER_WINDOW:
            raise AdCPRateLimitError(retry_after=_WINDOW_SECONDS)
        _recent_uploads.append(now)


def _create_asset_upload_impl(req: CreateAssetUploadRequest, identity: ResolvedIdentity) -> CreateAssetUploadResponse:
    config = _upload_settings()
    if not (
        config.r2_account_id and config.r2_access_key_id and config.r2_secret_access_key and config.r2_delivery_url
    ):
        raise AdCPConfigurationError()

    _reserve_upload()
    extension = "png" if req.content_type == "image/png" else "jpg"
    key = f"{quote(identity.tenant_id, safe='')}/{uuid4().hex}.{extension}"
    headers = {
        "Content-Type": req.content_type,
        "Content-Length": str(req.size_bytes),
        "If-None-Match": "*",
    }
    request = AWSRequest(
        method="PUT",
        url=f"https://{config.r2_account_id}.r2.cloudflarestorage.com/{config.r2_bucket}/{key}",
        headers=headers,
    )
    credentials = Credentials(
        config.r2_access_key_id.get_secret_value(), config.r2_secret_access_key.get_secret_value()
    )
    S3SigV4QueryAuth(credentials, "s3", "auto", expires=_TTL_SECONDS).add_auth(request)
    signed_at = datetime.strptime(request.context["timestamp"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    return CreateAssetUploadResponse(
        upload_url=request.url,
        upload_headers=headers,
        delivery_url=f"{str(config.r2_delivery_url).rstrip('/')}/{key}",
        expires_at=signed_at + timedelta(seconds=_TTL_SECONDS),
    )

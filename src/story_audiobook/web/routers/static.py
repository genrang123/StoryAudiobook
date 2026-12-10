"""Static index, favicon, and allowlisted asset routes."""

from __future__ import annotations

from http import HTTPStatus
from pathlib import Path

from fastapi import APIRouter, Depends, Request, Response

from ..dependencies import get_csrf_token
from ..headers import security_headers
from ..i18n import t
from ..responses import bytes_response
from ..service import WebServiceError

__all__ = ["ASSETS_DIR", "STATIC_ASSETS", "router"]

ASSETS_DIR = Path(__file__).resolve().parent.parent / "static"
STATIC_ASSETS: dict[str, str] = {
    "favicon.svg": "image/svg+xml",
    "fonts.css": "text/css; charset=utf-8",
    "fonts/nunito-wght-normal.woff2": "font/woff2",
    "fonts/nunito-wght-italic.woff2": "font/woff2",
    "fonts/ibm-plex-mono-400-normal.woff2": "font/woff2",
    "styles.css": "text/css; charset=utf-8",
    "tailwind.css": "text/css; charset=utf-8",
    "omni-batch.css": "text/css; charset=utf-8",
    "sakuga-feedback.css": "text/css; charset=utf-8",
    "studio-react.js": "text/javascript; charset=utf-8",
    "sakuga-fx.js": "text/javascript; charset=utf-8",
    "slider.js": "text/javascript; charset=utf-8",
    "button.js": "text/javascript; charset=utf-8",
    "toast.js": "text/javascript; charset=utf-8",
    "tabs.js": "text/javascript; charset=utf-8",
    "progress.js": "text/javascript; charset=utf-8",
    "components/sakuga-tokens.css": "text/css; charset=utf-8",
    "components/sakuga-controls.css": "text/css; charset=utf-8",
    "components/sakuga-core.js": "text/javascript; charset=utf-8",
    "components/sakuga-slider.js": "text/javascript; charset=utf-8",
    "components/demo.html": "text/html; charset=utf-8",
    "components/demo.css": "text/css; charset=utf-8",
}

router = APIRouter()


@router.api_route("/", methods=["GET", "HEAD"])
@router.api_route("/index.html", methods=["GET", "HEAD"])
def get_index(
    request: Request,
    csrf_token: str = Depends(get_csrf_token),
) -> Response:
    html_path = ASSETS_DIR / "index.html"
    html = html_path.read_text(encoding="utf-8").replace("{{CSRF_TOKEN}}", csrf_token)
    return bytes_response(
        HTTPStatus.OK,
        html.encode("utf-8"),
        "text/html; charset=utf-8",
        cache_control="no-store",
        head_only=request.method == "HEAD",
    )


@router.api_route("/favicon.ico", methods=["GET", "HEAD"])
def get_favicon(request: Request) -> Response:
    icon_path = ASSETS_DIR / "favicon.svg"
    if icon_path.is_file():
        return bytes_response(
            HTTPStatus.OK,
            icon_path.read_bytes(),
            "image/svg+xml",
            cache_control="no-cache",
            head_only=request.method == "HEAD",
        )
    headers = security_headers()
    headers["Content-Length"] = "0"
    return Response(content=b"", status_code=int(HTTPStatus.NO_CONTENT), headers=headers)


@router.api_route("/assets/{asset_path:path}", methods=["GET", "HEAD"])
def get_static_asset(request: Request, asset_path: str) -> Response:
    if getattr(request.state, "_has_encoded_slash", False):
        raise WebServiceError(t("Không tìm thấy tài nguyên tĩnh."), status=404, code="not_found")
    content_type = STATIC_ASSETS.get(asset_path)
    if content_type is None:
        raise WebServiceError(t("Không tìm thấy tài nguyên tĩnh."), status=404, code="not_found")
    if asset_path == "sakuga-fx.js":
        payload = (ASSETS_DIR / "components" / "sakuga-core.js").read_bytes()
    elif asset_path == "slider.js":
        core_bytes = (ASSETS_DIR / "components" / "sakuga-core.js").read_bytes()
        slider_bytes = (ASSETS_DIR / "components" / "sakuga-slider.js").read_bytes()
        payload = core_bytes + b"\n" + slider_bytes
    else:
        asset_file = ASSETS_DIR / asset_path
        if not asset_file.is_file():
            raise WebServiceError(t("Không tìm thấy tài nguyên tĩnh."), status=404, code="not_found")
        payload = asset_file.read_bytes()
    return bytes_response(
        HTTPStatus.OK,
        payload,
        content_type,
        cache_control="no-cache",
        head_only=request.method == "HEAD",
    )

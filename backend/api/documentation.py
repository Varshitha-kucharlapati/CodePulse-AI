"""OpenAPI viewers with pinned assets and a document-specific browser policy."""

from secrets import token_urlsafe

from fastapi import APIRouter
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse

router = APIRouter(include_in_schema=False)
CDN = "https://cdn.jsdelivr.net/npm"
SCHEMA = "/api/v1/openapi.json"
SWAGGER_JS = f"{CDN}/swagger-ui-dist@5.36.0/swagger-ui-bundle.js"
SWAGGER_CSS = f"{CDN}/swagger-ui-dist@5.36.0/swagger-ui.css"
REDOC_JS = f"{CDN}/redoc@2.5.2/bundles/redoc.standalone.js"
BASE_POLICY = (
    "default-src 'none'; connect-src 'self'; "
    "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)


def verified_asset(html: str, url: str, digest: str) -> str:
    return html.replace(f'"{url}"', f'"{url}" integrity="sha384-{digest}" crossorigin="anonymous"')


@router.get("/api/v1/docs", response_class=HTMLResponse)
def swagger():
    nonce = token_urlsafe(24)
    html = get_swagger_ui_html(
        openapi_url=SCHEMA,
        title="CodePulse AI - Swagger UI",
        swagger_js_url=SWAGGER_JS,
        swagger_css_url=SWAGGER_CSS,
        swagger_favicon_url="data:,",
        swagger_ui_parameters={"validatorUrl": None},
    ).body.decode()
    html = verified_asset(
        html, SWAGGER_JS, "fUpRgC19yPykTqzdrUbdAg8NTiu16NEKf9U12J+IJWCg8/1mEI8f2+PEIz60Wyd+"
    )
    html = verified_asset(
        html, SWAGGER_CSS, "z/AtSaOHGn5MJ5auAHXUypohywlIWLBZo1jeGmhdpVIbCnFhxAH92cwdV41oyINc"
    )
    policy = (
        f"{BASE_POLICY}; script-src 'nonce-{nonce}' {SWAGGER_JS}; "
        f"style-src {SWAGGER_CSS}; img-src 'self' data:"
    )
    return HTMLResponse(
        html.replace("<script>", f'<script nonce="{nonce}">', 1),
        headers={"Content-Security-Policy": policy, "Cache-Control": "no-store"},
    )


@router.get("/api/v1/redoc", response_class=HTMLResponse)
def redoc():
    html = get_redoc_html(
        openapi_url=SCHEMA,
        title="CodePulse AI - ReDoc",
        redoc_js_url=REDOC_JS,
        redoc_favicon_url="data:,",
        with_google_fonts=False,
    ).body.decode()
    html = verified_asset(
        html, REDOC_JS, "70P5pmIdaQdVbxvjhrcTDv1uKcKqalZ3OHi7S2J+uzDl0PW8dO6L+pHOpm9EEjGJ"
    )
    policy = (
        f"{BASE_POLICY}; script-src {REDOC_JS}; style-src 'unsafe-inline'; worker-src blob:; "
        "img-src 'self' data: https://cdn.redoc.ly/redoc/logo-mini.svg"
    )
    return HTMLResponse(
        html,
        headers={"Content-Security-Policy": policy},
    )

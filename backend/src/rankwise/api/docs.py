"""The API reference at `/api/docs`: Swagger UI, served from this origin.

FastAPI's own page loads Swagger UI from a public CDN and starts it with an inline script. Whatever
that CDN delivers would run with access to the whole API, so the files are bundled instead.
"""

from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

router = APIRouter(prefix="/docs", include_in_schema=False)

_STATIC = Path(__file__).parent / "static"
# The release that static/swagger-ui/README.md names. A test compares the files with these sums.
PINNED = {
    "swagger-ui-bundle.js": "b164c5a22535e40dae08c00271674a67e437ec195098c55fcedf8ffac7ac3c88",
    "swagger-ui.css": "7eb9f5a125e4bc9b3f0b71869b66d1a3d7c501f972f53d44ef91c2ae6c5bda5e",
    "favicon-32x32.png": "3ed612f41e050ca5e7000cad6f1cbe7e7da39f65fca99c02e99e6591056e5837",
}
_FILES = {name: _STATIC / "swagger-ui" / name for name in PINNED} | {
    "start.js": _STATIC / "start.js"
}
_MEDIA_TYPES = {".js": "text/javascript", ".css": "text/css", ".png": "image/png"}
# nginx sends the same policy. The API can be opened without it, on its own port.
_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-cache",
}

_PAGE = """<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Rankwise API</title>
    <link rel="icon" type="image/png" href="/api/docs/favicon-32x32.png">
    <link rel="stylesheet" href="/api/docs/swagger-ui.css">
  </head>
  <body>
    <div id="swagger-ui"></div>
    <script src="/api/docs/swagger-ui-bundle.js"></script>
    <script src="/api/docs/start.js"></script>
  </body>
</html>
"""


@router.get("")
async def get_docs() -> HTMLResponse:
    return HTMLResponse(_PAGE, headers=_HEADERS)


@router.get("/{name}")
async def get_docs_file(name: str) -> FileResponse:
    file = _FILES.get(name)
    if file is None:
        raise HTTPException(404)
    return FileResponse(file, media_type=_MEDIA_TYPES[file.suffix], headers=_HEADERS)


def describe_authentication(app: FastAPI) -> None:
    """Add the access token to the schema, which gives the page its "Authorize" button.

    Applies to all operations. The few that are open say so themselves.
    """
    describe = app.openapi

    def openapi() -> dict[str, Any]:
        schema = describe()
        schemes = schema.setdefault("components", {}).setdefault("securitySchemes", {})
        schemes["AccessToken"] = {
            "type": "http",
            "scheme": "bearer",
            "description": "The access token of this installation. The README says how to get it.",
        }
        schema["security"] = [{"AccessToken": []}]
        return schema

    app.openapi = openapi  # type: ignore[method-assign]

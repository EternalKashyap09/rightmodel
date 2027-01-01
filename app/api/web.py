"""The web page, and the saved results it shows."""

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.api.demo import MAX_QUESTION_CHARS
from app.api.deps import ServicesDep

FOLDER = Path(__file__).parent.parent / "web"
RESULTS = {"results": Path("artifacts/results.json"), "load_test": Path("artifacts/load_test.json")}
# Only our own files may run or load. This is a second guard, in case output is ever not escaped.
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}

router = APIRouter(tags=["web"])


@router.get("/", include_in_schema=False)
async def page() -> FileResponse:
    return FileResponse(FOLDER / "index.html", headers=HEADERS)


@router.get("/page-data", include_in_schema=False)
def page_data(services: ServicesDep) -> dict[str, Any]:
    """Numbers come only from files made by our own programs. A missing file gives null."""
    saved = {
        name: json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        for name, path in RESULTS.items()
    }
    return {
        **saved,
        "repo_url": services.settings.repo_url or None,
        "max_question_chars": MAX_QUESTION_CHARS,
    }

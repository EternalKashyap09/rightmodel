import json
from pathlib import Path

from tests.integration.conftest import Harness

SAVED = json.loads(Path("artifacts/results.json").read_text(encoding="utf-8"))


async def test_page_runs_only_our_own_files(api: Harness) -> None:
    page = await api.client.get("/")
    assert page.status_code == 200
    policy = page.headers["content-security-policy"]
    assert "default-src 'none'" in policy and "unsafe" not in policy
    assert "<script>" not in page.text and "style=" not in page.text
    for name in ("charts.js", "results.js", "demo.js", "style.css"):
        assert f"/static/{name}" in page.text
        assert (await api.client.get(f"/static/{name}")).status_code == 200


def test_page_never_inserts_html() -> None:
    for name in ("charts.js", "results.js", "demo.js", "examples.js"):
        code = Path("app/web", name).read_text(encoding="utf-8")
        for risky in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            assert risky not in code


async def test_page_data_is_the_saved_result(api: Harness) -> None:
    data = (await api.client.get("/page-data")).json()
    assert data["results"] == SAVED
    assert data["repo_url"] is None

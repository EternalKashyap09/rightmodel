import json
from pathlib import Path

SITE = Path("site")


def test_site_uses_the_current_files_and_results() -> None:
    """If this fails, run `uv run python -m ml.build_site`."""
    for name in ("charts.js", "results.js", "examples.js", "style.css"):
        assert (SITE / name).read_bytes() == Path("app/web", name).read_bytes()
    data = json.loads((SITE / "page-data.json").read_text(encoding="utf-8"))
    results = json.loads(Path("artifacts/results.json").read_text(encoding="utf-8"))
    assert data["results"] == results


def test_examples_are_saved_answers_and_include_mistakes() -> None:
    data = json.loads((SITE / "page-data.json").read_text(encoding="utf-8"))
    examples = data["examples"]
    assert len({e["id"] for e in examples}) == 12
    assert sum("mistake" in e["outcome"] for e in examples) == 3
    lines = Path("data/main/answers.jsonl").read_text(encoding="utf-8").splitlines()
    saved = {(row["question_id"], row["text"]) for row in map(json.loads, lines)}
    assert all((e["id"], e["full_answer"]) in saved for e in examples)


def test_site_never_contacts_our_server() -> None:
    page = (SITE / "index.html").read_text(encoding="utf-8")
    assert "/static/" not in page and "demo.js" not in page and "<form" not in page
    assert "Nothing on this page runs live" in page

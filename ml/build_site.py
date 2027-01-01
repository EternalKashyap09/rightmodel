"""Build the free results page in site/: the same charts as the live page, plus recorded examples.

    uv run python -m ml.build_site

The page calls no model and needs no server. Examples are not picked by hand: for each language and
each kind of outcome, one test question is drawn at random with a fixed seed.
"""

import json
import random
import shutil
from pathlib import Path
from typing import Any

from app.api.web import FOLDER as WEB
from app.routing.trained import load_router
from ml.evaluate import LANGUAGES
from ml.scoring import Question, final_answer
from ml.train import Answered

SITE = Path("site")
REPO_URL = "https://github.com/EternalKashyap09/rightmodel"
COPIED = ("charts.js", "results.js", "examples.js", "style.css")
SEED = 0
# Kind: (title, was it a good result?, sent to, is the question hard?, was the 4B model right?)
KINDS: dict[str, tuple[str, bool, str, bool, bool]] = {
    "saved": ("Money saved: the 4B model was enough", True, "cheap", False, True),
    "needed": ("The 26B model was needed: the 4B model got it wrong", True, "strong", True, False),
    "mistake": ("Router mistake: the 4B model was wrong", False, "cheap", False, False),
    "wasted": ("Money wasted: the 4B model was right too", False, "strong", False, True),
}
NAMES = {"cheap": "4B", "strong": "26B"}

RECORDED = """  <p class="notice"><strong>Nothing on this page runs live.</strong> It shows saved results and recorded answers.</p>
"""
EXAMPLES = """  <section id="examples" aria-labelledby="examples-title">
    <h2 id="examples-title">Recorded examples</h2>
    <p>These are real answers saved on 1 January 2027, not live ones. One question was drawn at random for each language and each of four outcomes, so that every kind of result appears.</p>
    <p>Half of them show the router doing badly. That is on purpose: <span id="mistake-rate"></span></p>
    <div id="examples-list"></div>
    <p class="quiet">Questions come from MASSIVE 1.1 (CC BY 4.0), Hinglish-TOP (Apache 2.0), MMLU-Pro (MIT) and ARC-Easy (CC BY-SA 4.0), with instructions added. Others were written for this project by an AI assistant, which also translated some.</p>
  </section>
"""


def short_answer(question: Question, reply: str) -> str:
    # A JSON answer has no "Answer:" line, so show all of it.
    text = " ".join(reply.split()) if question.scorer == "json" else final_answer(reply)
    return text if len(text) <= 120 else text[:117] + "..."


def build_examples() -> tuple[list[dict[str, Any]], dict[str, int]]:
    data = Answered({"test"})
    router = load_router()
    decisions = [router.decide(q.prompt) for q in data.questions]
    pools: dict[tuple[str, str], list[int]] = {}
    for i, (q, d) in enumerate(zip(data.questions, decisions, strict=True)):
        for kind, (_, _, route, hard, cheap_right) in KINDS.items():
            found = (d.route, q.difficulty == "hard", bool(data.correct["cheap"][i]))
            # The 26B model must be right, or the title would not be true.
            if found == (route, hard, cheap_right) and data.correct["strong"][i]:
                pools.setdefault((kind, q.language), []).append(i)
    draw = random.Random(SEED)  # noqa: S311 - a repeatable choice, not a secret
    examples = []
    for kind, (title, good, route, _, _) in KINDS.items():
        for language in LANGUAGES:
            i = draw.choice(pools[kind, language])
            q, p = data.questions[i], decisions[i].p_cheap_ok
            row = data.rows[route][i]  # type: ignore[index]
            examples.append(
                {
                    "id": q.id,
                    "outcome": title,
                    "good": good,
                    "language": LANGUAGES[q.language],
                    "question": q.prompt,
                    "source": q.source,
                    "sent_to": NAMES[route],
                    "p_cheap_ok": round(p or 0, 4),
                    "expected": q.answers[0],
                    "answers": {
                        NAMES[role]: {
                            "final": short_answer(q, rows[i]["text"]),
                            "correct": bool(data.correct[role][i]),
                        }
                        for role, rows in data.rows.items()
                    },
                    "full_answer": row["text"],
                    "cost_usd": round(float(data.cost[route][i]), 8),  # type: ignore[index]
                    "wait_ms": row["latency_ms"],
                }
            )
    wrong = sum(not data.correct[d.route][i] for i, d in enumerate(decisions))
    return examples, {"wrong": wrong, "questions": len(data.questions)}


def page() -> str:
    text = (WEB / "index.html").read_text(encoding="utf-8")
    before, rest = text.split("  <!-- live:start -->\n")
    after = rest.split("  <!-- live:end -->\n")[1]
    text = before + RECORDED + after.replace("  <!-- examples -->\n", EXAMPLES)
    changes = {
        '<script src="/static/demo.js" defer></script>': '<script src="/static/examples.js" defer></script>',
        'data-source="/page-data"': 'data-source="page-data.json"',
        "/static/": "",
        " Ask in English, Hindi or Hinglish.": " It was tested in English, Hindi and Hinglish.",
        '<a href="#how">': '<a href="#examples">Examples</a>\n    <a href="#how">',
        '<meta name="viewport"': '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "script-src 'self'; style-src 'self'; connect-src 'self'; img-src data:; base-uri 'none'; "
        'form-action \'none\'">\n<meta name="viewport"',
    }
    for old, new in changes.items():
        if old not in text:
            raise SystemExit(f"index.html has changed. Not found: {old}")
        text = text.replace(old, new)
    return text


def build() -> dict[str, str]:
    """Every file of the site, as text."""
    examples, mistakes = build_examples()
    data = {
        "results": json.loads(Path("artifacts/results.json").read_text(encoding="utf-8")),
        "examples": examples,
        "mistakes": mistakes,
        "repo_url": REPO_URL,
    }
    files = {name: (WEB / name).read_text(encoding="utf-8") for name in COPIED}
    files["index.html"] = page()
    files["page-data.json"] = json.dumps(data, ensure_ascii=False, indent=1) + "\n"
    return files


def main() -> None:
    if SITE.exists():
        shutil.rmtree(SITE)
    SITE.mkdir()
    for name, text in build().items():
        (SITE / name).write_text(text, encoding="utf-8", newline="\n")
    print(f"Wrote {SITE}/ . Look at it with: uv run python -m http.server 8080 --directory site")


if __name__ == "__main__":
    main()

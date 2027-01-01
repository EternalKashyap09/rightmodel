"""Write the README results and their chart from the saved result files.

    uv run python -m ml.report

No number is typed here by hand. The words describe one particular outcome, so `check_story` stops
the program if new results no longer fit them.
"""

import json
from html import escape
from pathlib import Path
from typing import Any

README = Path("README.md")
CHART = Path("artifacts/results.svg")
START, END = "<!-- results:start -->", "<!-- results:end -->"
Json = dict[str, Any]


def read(name: str) -> Json:
    saved: Json = json.loads(Path("artifacts", name).read_text(encoding="utf-8"))
    return saved


def pct(value: float, digits: int = 1) -> str:
    return f"{value * 100:.{digits}f}%"


def span(entry: Json, digits: int = 1) -> str:
    low, high = (f"{v * 100:.{digits}f}" for v in entry["ci95"])
    return f"{low} to {high}%"


def with_span(entry: Json) -> str:
    low, high = entry["ci95"]
    return pct(entry["value"]) + ("" if low == high else f" ({span(entry)})")


def check_story(r: Json) -> None:
    systems = r["systems"]
    ours, strong = systems["router_checker"], systems["always_strong"]
    lost = strong["accuracy"]["value"] - ours["accuracy"]["value"]
    gap = ours["accuracy_minus_always_strong"]["ci95"]
    facts = {
        "the router missed its quality target": lost > r["quality_margin"],
        "the true drop might still be within it": -gap[1] <= r["quality_margin"],
        "the saving is clearly above zero": ours["saving_vs_always_strong"]["ci95"][0] > 0,
        "the checker changed nothing": systems["router"]["accuracy"] == ours["accuracy"]
        and ours["escalation_rate"] == 0,
        "every hard question went to the strong model": r["breakdown"]["type"]["hard exam"][
            "router_checker"
        ]["saving_vs_always_strong"]["value"]
        == 0,
        "no other real option is at least as accurate and as cheap": not any(
            s["accuracy"]["value"] >= ours["accuracy"]["value"]
            and s["saving_vs_always_strong"]["value"] >= ours["saving_vs_always_strong"]["value"]
            for key, s in systems.items()
            if key not in ("router", "router_checker", "perfect")
        ),
        "it is clearly more accurate than random, length and option rules": all(
            r["router_checker_compared_with"][key]["accuracy_difference"]["ci95"][0] > 0
            for key in ("random", "length_rule", "options_rule")
        ),
        "all hard questions answered correctly": r["breakdown"]["type"]["hard exam"][
            "router_checker"
        ]["accuracy"]["value"]
        == 1,
        "the length rule is not clearly cheaper": not r["router_checker_compared_with"][
            "length_rule"
        ]["cost_per_1000_difference_usd"]["clear"],
        "two slow answers": r["strong_answers_slower_than_live_limit"] == 2,
    }
    wrong = [fact for fact, holds in facts.items() if not holds]
    if wrong:
        raise SystemExit(f"Rewrite the text. These no longer hold: {wrong}")


def options_table(r: Json) -> str:
    lines = [
        "| Option | Accuracy | Saving against always 26B | Sent to 26B | Escalated | Mean wait |",
        "|---|---|---|---|---|---|",
    ]
    for key, s in r["systems"].items():
        name = f"**{s['label']}**" if key == "router_checker" else s["label"]
        lines.append(
            f"| {name} | {with_span(s['accuracy'])} | {with_span(s['saving_vs_always_strong'])} "
            f"| {pct(s['share_answered_by_strong'], 0)} | {pct(s['escalation_rate'], 0)} "
            f"| {s['mean_wait_ms'] / 1000:.1f} s |"
        )
    return "\n".join(lines)


def chart(r: Json) -> str:
    """The same picture as the web page, as a file that GitHub can show."""
    width, height = 760, 420
    left, right, top, bottom = 50, 740, 40, 370
    x_max, y_min = 0.7, 0.6

    def x(v: float) -> float:
        return round(left + v / x_max * (right - left), 1)

    def y(v: float) -> float:
        return round(bottom - (v - y_min) / (1 - y_min) * (bottom - top), 1)

    def text(px: float, py: float, words: str, anchor: str = "start", extra: str = "") -> str:
        return f'<text x="{px}" y="{py}" text-anchor="{anchor}" {extra}>{escape(words)}</text>'

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" '
        'font-family="system-ui, sans-serif" font-size="12" fill="#666666">',
        "<title>Accuracy and saving of every option, with 95% confidence intervals</title>",
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        text(left, 20, "Accuracy. Up and to the right is better.", extra='fill="#191919"'),
    ]
    for tick in range(60, 101, 10):
        at = y(tick / 100)
        parts.append(f'<path d="M{left} {at}H{right}" stroke="#e7e7e7"/>')
        parts.append(text(left - 8, at + 4, f"{tick}%", "end"))
    for tick in range(0, 71, 10):
        parts.append(text(x(tick / 100), bottom + 18, f"{tick}%", "middle"))
    parts.append(
        text((left + right) / 2, height - 10, "Saving against always using the 26B model", "middle")
    )
    places: dict[str, tuple[int, int, str]] = {
        "always_cheap": (-12, -10, "end"),
        "options_rule": (-4, 24, "middle"),
        "always_strong": (10, -6, "start"),
        "router_checker": (14, 5, "start"),
        "perfect": (0, 22, "middle"),
    }
    for key, s in r["systems"].items():
        if key == "router":
            continue  # The same point as "router + checker". check_story makes sure of it.
        a, b = s["accuracy"], s["saving_vs_always_strong"]
        px, py = x(b["value"]), y(a["value"])
        main = key == "router_checker"
        color = "#257de0" if main else "#8a8a8a"
        parts.append(
            f'<path d="M{x(b["ci95"][0])} {py}H{x(b["ci95"][1])}M{px} {y(a["ci95"][0])}'
            f'V{y(a["ci95"][1])}" stroke="{color}" opacity="0.5"/>'
        )
        fill, ring = ("#ffffff", color) if key == "perfect" else (color, "#ffffff")
        parts.append(
            f'<circle cx="{px}" cy="{py}" r="{8 if main else 6}" fill="{fill}" stroke="{ring}" '
            'stroke-width="2"/>'
        )
        dx, dy, anchor = places.get(key, (12, -10, "start"))
        parts.append(
            text(
                px + dx,
                py + dy,
                s["label"],
                anchor,
                'fill="#191919" stroke="#ffffff" stroke-width="4" paint-order="stroke"'
                + (' font-weight="700"' if main else ""),
            )
        )
    return "\n".join([*parts, "</svg>"]) + "\n"


def readme_block(r: Json) -> str:
    systems = r["systems"]
    ours, strong = systems["router_checker"], systems["always_strong"]
    versus = r["router_checker_compared_with"]
    everyday = r["by_everyday_share"][-1]
    gap = ours["accuracy_minus_always_strong"]
    low, high = (abs(v) * 100 for v in reversed(gap["ci95"]))

    def gain(key: str) -> str:
        d = versus[key]["accuracy_difference"]
        return (
            f"{d['value'] * 100:.1f} points ({d['ci95'][0] * 100:.1f} to {d['ci95'][1] * 100:.1f})"
        )

    return f"""{START}
**In short: the router works, but not well enough.** With these two models, always using the larger one is the better choice.

**Bad**
- On {r["questions"]} test questions it was right {pct(ours["accuracy"]["value"])} of the time, against {pct(strong["accuracy"]["value"])} for always using the 26B model. That is
  {-gap["value"] * 100:.1f} points lower ({low:.1f} to {high:.1f}). The target, set before the test, was at most {r["quality_margin"] * 100:.0f}.
- It saved only {pct(ours["saving_vs_always_strong"]["value"])} ({span(ours["saving_vs_always_strong"])}), estimated at list price. Even a perfect router would have saved {pct(systems["perfect"]["saving_vs_always_strong"]["value"])}.
- It cannot tell which *everyday* questions the 4B model will get wrong. All of its lost accuracy is there: {pct(everyday["router_checker"]["accuracy"]["value"])}
  against {pct(everyday["always_strong"]["accuracy"]["value"])}.

**Good**
- It was clearly more accurate than random routing with the same share of 26B calls, by {gain("random")}.
- It was clearly more accurate than sending long questions to the 26B model, by {gain("length_rule")}. The difference in cost was too small to be sure of.
- It sent every hard question to the 26B model, and all {r["breakdown"]["type"]["hard exam"]["questions"]} were answered correctly. The 4B model alone got {pct(r["breakdown"]["type"]["hard exam"]["always_cheap"]["accuracy"]["value"], 0)} of them.

Brackets hold 95% confidence intervals.

![Accuracy and saving of every option, with 95% confidence intervals](artifacts/results.svg)

{options_table(r)}

The [results page](https://eternalkashyap09.github.io/rightmodel/) has results by language and type of question, and recorded examples.
{END}"""


def build() -> dict[Path, str]:
    r, training, load = read("results.json"), read("training.json"), read("load_test.json")
    check_story(r)
    if not r["router_version"] == training["router_version"] == load["router_version"]:
        raise SystemExit("The result files were made with different routers.")
    readme = README.read_text(encoding="utf-8")
    before, after = readme.split(START)[0], readme.split(END)[1]
    return {
        CHART: chart(r),
        README: before + readme_block(r) + after,
    }


def main() -> None:
    for path, text in build().items():
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"Wrote {path}")


if __name__ == "__main__":
    main()

"""Check a running server from the outside. Sends four short questions.

    uv run python -m scripts.smoke_test --url http://localhost:8000

Reads the API key from the RIGHTMODEL_API_KEY environment variable.
"""

import argparse
import json
import os
import sys

import httpx

QUESTION = [{"role": "user", "content": "What is the capital of India? Reply with one word."}]


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")
    return ok


def ask(client: httpx.Client, model: str) -> bool:
    body = {"model": model, "messages": QUESTION, "temperature": 0}
    response = client.post("/v1/chat/completions", json=body)
    if response.status_code != 200:
        return check(model, False, response.text[:300])
    data = response.json()
    info = data["rightmodel"]
    text = data["choices"][0]["message"]["content"]
    # A fallback answer would hide a broken provider, so the requested model must answer.
    ok = bool(text) and (model == "auto" or info["route"] == model)
    cost = info["estimated_cost_usd"]
    return check(
        model, ok, f"{data['model']}: {text!r} ({info['reason']}, ${cost:.6f} at list price)"
    )


def ask_stream(client: httpx.Client) -> bool:
    body = {"model": "cheap", "messages": QUESTION, "temperature": 0, "stream": True}
    text, info = "", None
    lines: list[str] = []
    with client.stream("POST", "/v1/chat/completions", json=body) as response:
        for line in response.iter_lines():
            if line.startswith("data: "):
                lines.append(line.removeprefix("data: "))
    for line in lines:
        if line != "[DONE]":
            event = json.loads(line)
            text += "".join(c["delta"].get("content", "") for c in event.get("choices", []))
            info = event.get("rightmodel", info)
    ok = bool(text and info) and lines[-1] == "[DONE]"
    return check("stream", ok, repr(text))


def main() -> None:
    parser = argparse.ArgumentParser(description="Check a running RightModel server.")
    parser.add_argument("--url", default="http://localhost:8000")
    args = parser.parse_args()
    key = os.environ.get("RIGHTMODEL_API_KEY")
    if not key:
        sys.exit("Set RIGHTMODEL_API_KEY first.")

    with httpx.Client(base_url=args.url, timeout=150) as client:
        results = [
            check(path, client.get(path).status_code == 200) for path in ("/healthz", "/readyz")
        ]
        denied = client.post("/v1/chat/completions", json={"model": "auto", "messages": QUESTION})
        results.append(check("no key is refused", denied.status_code == 401))
        client.headers["Authorization"] = f"Bearer {key}"
        results += [ask(client, model) for model in ("cheap", "strong", "auto")]
        results.append(ask_stream(client))
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()

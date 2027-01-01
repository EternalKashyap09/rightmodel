"""Lock the dataset before any model answers it. Later changes to it make a test fail.

uv run python -m ml.freeze
"""

import hashlib
import json
from datetime import date
from pathlib import Path

FOLDER = Path("data/main")
FROZEN = FOLDER / "frozen.json"


def checksums(folder: Path = FOLDER) -> dict[str, str]:
    """One checksum for all questions, and one for the test questions alone."""
    lines = (folder / "questions.jsonl").read_text(encoding="utf-8").splitlines()
    test = [line for line in lines if json.loads(line)["split"] == "test"]
    return {
        name: hashlib.sha256("\n".join(chosen).encode()).hexdigest()
        for name, chosen in (("all_questions_sha256", lines), ("test_questions_sha256", test))
    }


def check_frozen() -> dict[str, str]:
    """Stop if the questions are not the frozen ones."""
    saved = json.loads(FROZEN.read_text(encoding="utf-8"))
    found = checksums()
    if any(saved[name] != value for name, value in found.items()):
        raise SystemExit("data/main/questions.jsonl has changed since it was frozen.")
    return found


if __name__ == "__main__":
    if FROZEN.exists():
        raise SystemExit("The dataset is already frozen.")
    record = {"frozen_on": date.today().isoformat(), **checksums()}
    FROZEN.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(FROZEN.read_text(encoding="utf-8"))

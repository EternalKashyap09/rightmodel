"""Build data/main: 500 different questions, split into train, validation and test.

    uv run python -m ml.build_dataset

The mix is fixed in config/dataset_mix.yaml, the rows in data/main/selection.yaml and our
translations in data/main/translations. Downloads are checked against known checksums.
"""

import csv
import hashlib
import io
import json
import random
import re
import tarfile
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pyarrow.parquet as pq  # type: ignore[import-untyped]
import yaml

from ml.scoring import Language, Question

FOLDER = Path("data/main")
RAW = Path("data/raw")
MIX = Path("config/dataset_mix.yaml")
SEED = 20270102
LANGUAGES: tuple[Language, ...] = ("en", "hi", "hinglish")
HF = "https://huggingface.co/datasets"
MASSIVE_URL = (
    "https://amazon-massive-nlu-dataset.s3.amazonaws.com/amazon-massive-dataset-1.1.tar.gz"
)
TOP_COMMIT = "fdd3998a6573130659bfa1ce4b1ebe698df2bf3a"
# File name: (URL, file inside the archive if any, SHA-256)
DOWNLOADS = {
    "gsm8k_test.parquet": (
        f"{HF}/openai/gsm8k/resolve/740312add8/main/test-00000-of-00001.parquet",
        None,
        "ee7b8da9e381df27b9e3f7758a159ab2bdaa4dbaa910546cbbc47e0cb44e4f59",
    ),
    "arc_easy_test.parquet": (
        f"{HF}/allenai/ai2_arc/resolve/210d026faf/ARC-Easy/test-00000-of-00001.parquet",
        None,
        "4160597d618ae851c7eb04e281574f3f654776216ac6b6641588d64527b47177",
    ),
    "mmlu_pro.parquet": (
        f"{HF}/TIGER-Lab/MMLU-Pro/resolve/b189ec765a/data/test-00000-of-00001.parquet",
        None,
        "0e24a191921c2f453518a537a8b2117bd137e7714d4ef1565e9ba06c1ecb9ad8",
    ),
    "hinglish_top_test.tsv": (
        "https://raw.githubusercontent.com/google-research-datasets/Hinglish-TOP-Dataset/"
        f"{TOP_COMMIT}/Dataset/Human%20Annotated%20Data/test.tsv",
        None,
        "9f7bd4f80b15956143b4188a113981735264944ac825d6231b60cc2444533791",
    ),
    "massive_en.jsonl": (
        MASSIVE_URL,
        "1.1/data/en-US.jsonl",
        "c70f75c6a543a26e249ec383df67733ad9b1066f6c0406c2e04a3f03356e407e",
    ),
    "massive_hi.jsonl": (
        MASSIVE_URL,
        "1.1/data/hi-IN.jsonl",
        "5ec38fdc3a424ba4ce85de7f8c2ac0a3a8838417f1df60a4a8cc5ea4fd1e700c",
    ),
}
OURS = "translated by an AI assistant"

# The 11 requests, as each source names them.
INTENTS = {
    "set_alarm": ("alarm_set", "CREATE_ALARM"),
    "cancel_alarm": ("alarm_remove", "DELETE_ALARM"),
    "check_alarm": ("alarm_query", "GET_ALARM"),
    "check_weather": ("weather_query", "GET_WEATHER"),
    "play_music": ("play_music", "PLAY_MUSIC"),
    "check_traffic": ("transport_traffic", "GET_INFO_TRAFFIC"),
    "add_reminder": ("calendar_set", "CREATE_REMINDER"),
    "delete_reminder": ("calendar_remove", "DELETE_REMINDER"),
    "check_reminders": ("calendar_query", "GET_REMINDER"),
    "send_message": ("email_sendemail", "SEND_MESSAGE"),
    "find_events": ("recommendation_events", "GET_EVENT"),
}
SLOTS = {
    "place": ("place_name", "LOCATION"),
    "destination": ("", "DESTINATION"),
    "company": ("business_name", ""),
    "musician": ("artist_name", "MUSIC_ARTIST_NAME"),
    "person": ("person", ""),
    "recipient": ("", "RECIPIENT"),
}
# Marked spans that include more or less than the name itself. All listed forms are accepted.
MORE_ANSWERS = {
    "12294": ["the metropolitan opera house"],
    "4048": ["charley's steakhouse"],
    "3276": ["shibaru sushi"],
    "5627": ["the beatles"],
    "14912": ["president madison"],
    "15982": ["petey"],
    "14063": ["elvis presley"],
    "1923": ["लखनऊ"],
}
CLASSIFY: dict[Language, str] = {
    "en": "Which of these does the message ask for? {labels}\nThe words reminder and reminders "
    "also cover calendar entries and meetings. An email counts as a message.\n"
    'Message: "{text}"\nEnd with one line in this form: Answer: <one of the names above>',
    "hi": "यह संदेश इनमें से क्या करने को कहता है? {labels}\nreminder और reminders में कैलेंडर के "
    "कार्यक्रम और बैठकें भी शामिल हैं। ईमेल भी message माना जाएगा।\n"
    'संदेश: "{text}"\nअंत में एक पंक्ति इस रूप में लिखें: Answer: <ऊपर दिए नामों में से एक>',
    "hinglish": "Yeh message inmein se kya karne ko kehta hai? {labels}\nreminder aur reminders "
    "mein calendar ke events aur meetings bhi shamil hain. Email bhi message maana jayega.\n"
    'Message: "{text}"\nEnd mein ek line is form mein likho: Answer: <upar diye naamon mein se ek>',
}
EXTRACT: dict[Language, str] = {
    "en": "Copy the name of the {what} from this message, exactly as written and with no other "
    'words.\nMessage: "{text}"\nEnd with one line in this form: Answer: <name>',
    "hi": "इस संदेश में से {what} का नाम ठीक वैसे ही लिखें जैसे दिया है, और कोई दूसरा शब्द न जोड़ें।\n"
    'संदेश: "{text}"\nअंत में एक पंक्ति इस रूप में लिखें: Answer: <नाम>',
    "hinglish": "Is message mein se {what} ka naam waise hi likho jaise diya hai, aur koi doosra "
    'word mat jodo.\nMessage: "{text}"\nEnd mein ek line is form mein likho: Answer: <naam>',
}
WHAT: dict[Language, dict[str, str]] = {
    "en": {
        "place": "place",
        "company": "company or organisation",
        "musician": "singer or band",
        "person": "person",
    },
    "hi": {"place": "जगह", "company": "कंपनी", "musician": "गायक या गायिका", "person": "व्यक्ति"},
    "hinglish": {
        "place": "jagah",
        "destination": "jahan jaana hai us jagah",
        "recipient": "jisko message karna hai us insaan",
        "musician": "singer ya band",
    },
}
NUMBER_TAIL: dict[Language, str] = {
    "en": "End with one line in this form: Answer: <number>",
    "hi": "अंत में एक पंक्ति इस रूप में लिखें: Answer: <संख्या>",
    "hinglish": "End mein ek line is form mein likho: Answer: <number>",
}
LETTER_TAIL: dict[Language, str] = {
    "en": "End with one line in this form: Answer: <letter>",
    "hi": "अंत में एक पंक्ति इस रूप में लिखें: Answer: <अक्षर>",
    "hinglish": "End mein ek line is form mein likho: Answer: <letter>",
}
Row = dict[str, Any]


def download() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    fetched: dict[str, bytes] = {}
    for name, (url, member, checksum) in DOWNLOADS.items():
        path = RAW / name
        if not path.exists():
            if url not in fetched:
                fetched[url] = (
                    httpx.get(url, follow_redirects=True, timeout=120).raise_for_status().content
                )
            body = fetched[url]
            if member:
                with tarfile.open(fileobj=io.BytesIO(body)) as archive:
                    file = archive.extractfile(member)
                    body = file.read() if file else b""
            path.write_bytes(body)
        if hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
            raise SystemExit(f"{path} is not the file this dataset was built from.")


def read_requests(language: Language) -> dict[str, Row]:
    """Assistant requests by ID: the text, what it asks for, and its marked names."""
    rows: dict[str, Row] = {}
    if language == "hinglish":
        with (RAW / "hinglish_top_test.tsv").open(encoding="utf-8", newline="") as file:
            reader = csv.DictReader(file, delimiter="\t", quoting=csv.QUOTE_NONE)
            for number, row in enumerate(reader):
                parse = row["cs_parse"]
                rows[str(number)] = {
                    "text": row["cs_query"].strip(),
                    "intent": parse[4:].split(" ", 1)[0],
                    "slots": re.findall(r"\[SL:([A-Z_]+) ([^\[\]]+?) \]", parse),
                }
        return rows
    for line in (RAW / f"massive_{language}.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        rows[row["id"]] = {
            "text": row["utt"],
            "intent": row["intent"],
            "slots": re.findall(r"\[([a-z_]+) : ([^\]]+)\]", row["annot_utt"]),
        }
    return rows


def read_translations(language: Language) -> dict[str, str]:
    """Blocks of "## key" followed by the text."""
    blocks = (FOLDER / "translations" / f"{language}.txt").read_text(encoding="utf-8")
    found: dict[str, str] = {}
    for block in re.split(r"^## ", blocks, flags=re.MULTILINE)[1:]:
        key, text = block.split("\n", 1)
        if key.strip() in found:
            raise ValueError(f"{key} is translated twice")
        found[key.strip()] = text.strip()
    return found


def requests_questions(selection: Row, language: Language) -> Iterator[Row]:
    rows = read_requests(language)
    column = 1 if language == "hinglish" else 0
    source = (
        f"Hinglish-TOP@{TOP_COMMIT[:10]} (Apache-2.0)"
        if language == "hinglish"
        else "MASSIVE 1.1 (CC BY 4.0)"
    )
    prefix = "top" if language == "hinglish" else "massive"
    labels = ", ".join(INTENTS)
    for label, numbers in selection["classification"][language].items():
        for number in numbers:
            row = rows[str(number)]
            if row["intent"] != INTENTS[label][column]:
                raise ValueError(f"{prefix}-{number} is {row['intent']}, not {label}")
            yield {
                "group_id": f"{prefix}-{number}",
                "type": "classification",
                "subject": label,
                "content": row["text"],
                "prompt": CLASSIFY[language].format(labels=labels, text=row["text"]),
                "scorer": "text",
                "answers": [label],
                "source": source,
            }
    for kind, numbers in selection["extraction"][language].items():
        for number in numbers:
            row = rows[str(number)]
            marked = [text.strip() for slot, text in row["slots"] if slot == SLOTS[kind][column]]
            if len(marked) != 1:
                raise ValueError(f"{prefix}-{number} has {len(marked)} names for {kind}")
            extra = MORE_ANSWERS.get(str(number), []) if language != "hinglish" else []
            yield {
                "group_id": f"{prefix}-{number}",
                "type": "extraction",
                "subject": kind,
                "content": row["text"],
                "prompt": EXTRACT[language].format(what=WHAT[language][kind], text=row["text"]),
                "scorer": "text",
                "answers": list(dict.fromkeys([*marked, *extra])),
                "source": source,
            }


def benchmark_questions(selection: Row, language: Language) -> Iterator[Row]:
    translated = {} if language == "en" else read_translations(language)
    used = set()

    def text_for(key: str, english: str) -> str:
        if language == "en":
            return english
        used.add(key)
        return translated[key]

    note = "" if language == "en" else f", {OURS}"
    gsm = pq.read_table(RAW / "gsm8k_test.parquet").to_pylist()
    for number in selection["arithmetic"][language]:
        text = text_for(f"gsm8k-{number}", gsm[number]["question"].strip())
        yield {
            "group_id": f"gsm8k-{number}",
            "type": "arithmetic",
            "content": text,
            "original": gsm[number]["question"].strip(),
            "prompt": f"{text}\n{NUMBER_TAIL[language]}",
            "scorer": "number",
            "answers": [gsm[number]["answer"].split("####")[1].strip().replace(",", "")],
            "source": f"GSM8K test@740312add8 (MIT){note}",
        }
    arc = {r["id"]: r for r in pq.read_table(RAW / "arc_easy_test.parquet").to_pylist()}
    for key in selection["knowledge"][language]:
        row = arc[key]
        options = zip(row["choices"]["label"], row["choices"]["text"], strict=True)
        english = "\n".join([row["question"].strip(), *(f"{a}) {b}" for a, b in options)])
        text = text_for(f"arc-{key}", english)
        yield {
            "group_id": f"arc-{key}",
            "type": "multiple_choice",
            "subject": "knowledge",
            "content": text,
            "original": english,
            "prompt": f"{text}\n{LETTER_TAIL[language]}",
            "scorer": "choice",
            "answers": [row["answerKey"]],
            "source": f"ARC-Easy test@210d026faf (CC BY-SA 4.0){note}",
        }
    exam = {r["question_id"]: r for r in pq.read_table(RAW / "mmlu_pro.parquet").to_pylist()}
    for number in selection["exam"][language]:
        row = exam[number]
        question = text_for(f"mmlu-{number}", row["question"].strip())
        letters = "ABCDEFGHIJ"
        choices = [f"{a}) {b.strip()}" for a, b in zip(letters, row["options"], strict=True)]
        text = "\n".join([question, *choices])
        yield {
            "group_id": f"mmlu-pro-{number}",
            "type": "multiple_choice",
            "subject": row["category"],
            "difficulty": "hard",
            "content": text,
            "original": row["question"].strip(),
            "prompt": f"{text}\n{LETTER_TAIL[language]}",
            "scorer": "choice",
            "answers": [row["answer"]],
            "source": f"MMLU-Pro@b189ec765a (MIT){note}",
        }
    if unused := set(translated) - used:
        raise ValueError(f"Translations that no question uses: {sorted(unused)}")


def format_questions(language: Language) -> Iterator[Row]:
    written = yaml.safe_load((FOLDER / "format_questions.yaml").read_text(encoding="utf-8"))
    for number, item in enumerate(written[language], start=1):
        yield {
            "group_id": f"format-{language}-{number:02}",
            "type": "format",
            "content": item["text"],
            "prompt": f"{item['text']}\n{item['ask']}",
            "scorer": item["scorer"],
            "answers": [item["answer"]],
            "source": "written by an AI assistant for this project",
        }


def build() -> tuple[list[Question], dict[str, str]]:
    """All questions, and the English original of each translated one."""
    selection = yaml.safe_load((FOLDER / "selection.yaml").read_text(encoding="utf-8"))
    rng = random.Random(SEED)  # noqa: S311 - a repeatable split, not a secret
    originals: dict[str, str] = {}
    cells: dict[tuple[str, str, str], list[Row]] = {}
    for language in LANGUAGES:
        for row in (
            *requests_questions(selection, language),
            *benchmark_questions(selection, language),
            *format_questions(language),
        ):
            row = {"difficulty": "easy", "language": language, "id": row["group_id"], **row}
            original = row.pop("original", None)
            if original and language != "en":
                originals[row["id"]] = original
            cells.setdefault((row["difficulty"], row["type"], language), []).append(row)
    # Dealing out each cell in turn with this pattern gives exactly 50%, 10% and 40% overall,
    # and nearly the same shares of every language and type.
    pattern = [
        "train",
        "test",
        "train",
        "test",
        "train",
        "validation",
        "train",
        "test",
        "train",
        "test",
    ]
    questions: list[Question] = []
    for _, rows in sorted(cells.items()):
        rng.shuffle(rows)
        for row in rows:
            split = pattern[len(questions) % len(pattern)]
            questions.append(Question.model_validate({**row, "split": split}))
    return questions, originals


def check_mix(questions: list[Question]) -> None:
    mix = yaml.safe_load(MIX.read_text(encoding="utf-8"))
    names = {"knowledge": ("multiple_choice", "easy"), "exam": ("multiple_choice", "hard")}
    wanted = Counter(
        {
            (*names.get(name, (name, "easy")), language): count
            for part in mix["counts"].values()
            for name, by_language in part.items()
            for language, count in by_language.items()
        }
    )
    if Counter((q.type, q.difficulty, q.language) for q in questions) != wanted:
        raise SystemExit("The questions do not match config/dataset_mix.yaml.")
    if Counter(q.split for q in questions) != Counter(mix["split"]):
        raise SystemExit("The split does not match config/dataset_mix.yaml.")


def main() -> None:
    download()
    questions, originals = build()
    check_mix(questions)
    lines = [json.dumps(q.model_dump(), ensure_ascii=False) for q in questions]
    (FOLDER / "questions.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    (FOLDER / "originals.json").write_text(
        json.dumps(originals, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    print(f"{len(questions)} questions:", dict(Counter(q.split for q in questions)))


if __name__ == "__main__":
    main()

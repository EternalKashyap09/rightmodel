"""Automatic scoring. Every question has a known answer, so no model judges another."""

import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, ConfigDict

Scorer = Literal["number", "choice", "text", "exact", "json"]
Language = Literal["en", "hi", "hinglish"]


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    group_id: str  # Shared by all translations of one question.
    language: Language
    type: Literal["arithmetic", "multiple_choice", "extraction", "classification", "format"]
    subject: str = ""
    difficulty: Literal["easy", "medium", "hard"]
    prompt: str
    scorer: Scorer
    answers: list[str]  # Any one of these is correct.
    source: str
    content: str = ""  # The question without our instructions, for finding near-duplicates.
    split: Literal["train", "validation", "test"] | None = None


_ANSWER_LINE = re.compile(r"answer\s*(?:is)?\s*[:：]\s*(.+)", re.IGNORECASE)
_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")
_CHOICE = re.compile(r"(?<![A-Za-z])([A-J])(?![A-Za-z])")


def final_answer(text: str) -> str:
    """The text after the last "Answer:", or the last line if the model left that out."""
    plain = re.sub(r"\\boxed\{([^}]*)\}", r"\1", text).replace("*", "").replace("`", "")
    found = _ANSWER_LINE.findall(plain)
    if found:
        return str(found[-1]).strip(" \t<>$")
    lines = [line.strip() for line in plain.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def _number(text: str) -> Decimal | None:
    # NFKC does not change Hindi digits, but unicodedata.digit reads them.
    ascii_text = "".join(
        str(unicodedata.digit(c)) if unicodedata.digit(c, None) is not None else c for c in text
    )
    match = _NUMBER.search(ascii_text)
    if not match:
        return None
    try:
        return Decimal(match.group().replace(",", ""))
    except InvalidOperation:
        return None


def _simplify(text: str) -> str:
    return re.sub(r"[\s.।\"']+", " ", text).strip().casefold()


def is_correct(question: Question, reply: str) -> bool:
    if question.scorer == "json":
        # A code fence is accepted, because callers routinely strip it.
        body = re.sub(r"^```(?:json)?\s*|\s*```$", "", reply.strip())
        try:
            return any(json.loads(body) == json.loads(a) for a in question.answers)
        except ValueError:
            return False
    answer = final_answer(reply)
    if question.scorer == "number":
        value = _number(answer)
        return value is not None and any(value == Decimal(a) for a in question.answers)
    if question.scorer == "choice":
        match = _CHOICE.search(answer)
        return match is not None and match.group(1) in question.answers
    if question.scorer == "exact":
        return answer in question.answers
    return _simplify(answer) in {_simplify(a) for a in question.answers}

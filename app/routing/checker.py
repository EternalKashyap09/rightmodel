"""Looks for signs that the cheap model's answer is bad. Uses fixed rules, not a model."""

import json
import re
from typing import Literal

from app.routing.features import detect_language

Problem = Literal[
    "empty_answer", "cut_off", "broken_json", "missing_format", "wrong_language", "refusal"
]

_WANTS_JSON = re.compile(r"\bjson\b", re.IGNORECASE)
_WANTS_ANSWER_LINE = re.compile(r"\bAnswer:")
_HAS_ANSWER_LINE = re.compile(r"answer\s*(?:is)?\W{0,4}[:：]", re.IGNORECASE)
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_LATIN_WORD = re.compile(r"[A-Za-z]{2,}")
_DEVANAGARI = re.compile(r"[\u0900-\u097f]")
_REFUSAL = re.compile(
    r"\b(i can(?:'|’)?t|i cannot|i(?:'|’)?m (?:sorry|unable)|i am (?:sorry|unable)|as an ai)\b"
    r"|maaf kar|मैं .{0,40}(?:असमर्थ|नहीं कर सकता|नहीं कर सकती)|क्षमा करें|माफ़? कर",
    re.IGNORECASE,
)
LONG_ENOUGH_TO_JUDGE = 15  # Words. Short answers are often just a name or a label.
SHORT_REPLY = 400  # Characters. Long replies that say "I can't" have usually also answered.


def find_problem(question: str, answer: str, finish_reason: str) -> Problem | None:
    """The first problem found, or None if the answer looks fine."""
    text = answer.strip()
    if not text:
        return "empty_answer"
    if finish_reason == "length":
        return "cut_off"
    if _WANTS_JSON.search(question):
        try:
            json.loads(_FENCE.sub("", text))
        except ValueError:
            return "broken_json"
        return None
    if _REFUSAL.search(text) and len(text) < SHORT_REPLY:
        return "refusal"
    if _WANTS_ANSWER_LINE.search(question) and not _HAS_ANSWER_LINE.search(text):
        return "missing_format"
    if _wrong_language(question, text):
        return "wrong_language"
    return None


def _wrong_language(question: str, answer: str) -> bool:
    asked_in_hindi = detect_language(question) == "hi"
    hindi_letters = len(_DEVANAGARI.findall(answer))
    if asked_in_hindi:
        return hindi_letters == 0 and len(_LATIN_WORD.findall(answer)) >= LONG_ENOUGH_TO_JUDGE
    # English and Hinglish are both written in Roman letters, so we do not tell them apart here.
    asked_about_hindi = _DEVANAGARI.search(question) or "hindi" in question.lower()
    return not asked_about_hindi and hindi_letters > len(answer) / 2

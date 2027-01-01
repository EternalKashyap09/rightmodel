"""Facts about a question that are known before any model answers it."""

import math
import re
from typing import Literal

Language = Literal["en", "hi", "hinglish"]

# Common Hindi words in Roman letters. Words that are also English ("to", "me", "main",
# "is", "the", "hum") are left out, because they would mark English text as Hinglish.
_HINGLISH_TEXT = """
hai hain ho hoga hogi kya kyu kyun kyon kaise kaisa kab kahan kaun kitna kitne kitni
nahi nahin mera meri mere mujhe tera teri tum aap aapka hamara uska uski unka iska iski
ka ki ke ko se mein aur ya lekin agar toh bhi sirf bahut thoda karo karna karke kar
raha rahi rahe tha thi batao bataye bataiye samjhao dijiye chahiye wala wali jaise
kuch sab ek paanch din saal paisa rupaye ghar
"""
HINGLISH_WORDS = frozenset(_HINGLISH_TEXT.split())
_LATIN_WORD = re.compile(r"[a-z]+")
_DEVANAGARI_WORD = re.compile(r"[\u0900-\u097f]+")


def detect_language(text: str) -> Language:
    # Count words, not letters: Python does not treat Hindi vowel signs as letters.
    latin = _LATIN_WORD.findall(text.lower())
    devanagari = _DEVANAGARI_WORD.findall(text)
    if devanagari and len(devanagari) / (len(latin) + len(devanagari)) >= 0.3:
        return "hi"
    hits = sum(word in HINGLISH_WORDS for word in latin)
    if hits >= 2 and hits / len(latin) >= 0.15:
        return "hinglish"
    return "en"


_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_OPTION = re.compile(r"^\s*\(?[A-J][).]\s", re.MULTILINE)
_QUANTITY = re.compile(
    r"\bhow (?:many|much|long|far|fast|old)\b|\b(?:calculate|find the|total|percent)\b"
    r"|\bkitn[aei]\b|कितन|कुल|[%$₹=]",
    re.IGNORECASE,
)
SIMPLE_FEATURES = (
    "log_characters",
    "log_words",
    "log_numbers",
    "digit_share",
    "asks_for_quantity",
    "has_options",
    "wants_json",
    "is_hindi",
    "is_hinglish",
)


def count_options(text: str) -> int:
    return len(_OPTION.findall(text))


def simple_features(text: str) -> list[float]:
    """One number for each name in SIMPLE_FEATURES, in the same order.

    The number of options is left out on purpose. In our dataset every hard question has ten, so
    a router could learn to count options instead of learning what makes a question hard.
    """
    language = detect_language(text)
    return [
        math.log1p(len(text)),
        math.log1p(len(text.split())),
        math.log1p(len(_NUMBER.findall(text))),
        sum(c.isdigit() for c in text) / max(len(text), 1),
        float(bool(_QUANTITY.search(text))),
        float(count_options(text) >= 2),
        float(bool(re.search(r"\bjson\b", text, re.IGNORECASE))),
        float(language == "hi"),
        float(language == "hinglish"),
    ]

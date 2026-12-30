"""Facts about a question that are known before any model answers it."""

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

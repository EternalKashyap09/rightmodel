"""A router for tests. It needs no model file, and its choices are easy to predict."""

import re

from app.routing.policy import Decision


class SimpleRuleRouter:
    """Sends long, numeric and hard-looking questions to the strong model."""

    version = "simple-rule-1"
    max_chars = 400
    max_numbers = 2
    _hard_cues = re.compile(
        r"\b(prove|derive|step by step|algorithm|optimi[sz]e|debug|refactor)\b|```|सिद्ध",
        re.IGNORECASE,
    )

    def decide(self, question: str) -> Decision:
        if len(question) > self.max_chars:
            return Decision("strong", "rule_long_question")
        if len(re.findall(r"\d+", question)) > self.max_numbers:
            return Decision("strong", "rule_many_numbers")
        if self._hard_cues.search(question):
            return Decision("strong", "rule_hard_cue")
        return Decision("cheap", "rule_simple_question")

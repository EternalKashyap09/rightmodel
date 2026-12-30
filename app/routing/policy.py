"""Decides which model answers. Phase 4 replaces SimpleRuleRouter with the trained router."""

import logging
import re
from dataclasses import dataclass
from typing import Literal, Protocol

from app.core.settings import Role

log = logging.getLogger(__name__)

RequestedModel = Literal["auto", "cheap", "strong"]


@dataclass(frozen=True)
class Decision:
    route: Role
    reason: str
    p_cheap_ok: float | None = None


class Router(Protocol):
    version: str

    def decide(self, question: str) -> Decision: ...


class SimpleRuleRouter:
    """A placeholder with hand-picked limits. It has not been evaluated."""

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


def choose_route(requested: RequestedModel, question: str, router: Router) -> Decision:
    if requested != "auto":
        return Decision(requested, "requested_by_caller")
    try:
        return router.decide(question)
    except Exception:  # Any router fault must still produce an answer.
        log.exception("router failed")
        return Decision("strong", "router_error")

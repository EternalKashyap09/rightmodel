"""Decides which model answers. The trained router itself is in trained.py."""

import logging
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


class StrongOnlyRouter:
    """Used when the trained router cannot load. Costs more, but never gives a worse answer."""

    version = "none"

    def decide(self, question: str) -> Decision:
        return Decision("strong", "router_unavailable")


def choose_route(requested: RequestedModel, question: str, router: Router) -> Decision:
    if requested != "auto":
        return Decision(requested, "requested_by_caller")
    try:
        return router.decide(question)
    except Exception:  # Any router fault must still produce an answer.
        log.exception("router failed")
        return Decision("strong", "router_error")

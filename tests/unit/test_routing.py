import pytest

from app.main import build_router
from app.routing.features import detect_language
from app.routing.policy import Decision, StrongOnlyRouter, choose_route
from tests.fakes import SimpleRuleRouter


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("What is the capital of India?", "en"),
        ("The main thing is to tell me the time", "en"),
        ("भारत की राजधानी क्या है?", "hi"),
        ("GST का full form क्या है?", "hi"),
        ("India ki capital kya hai?", "hinglish"),
        ("Mujhe ye concept samjhao, short mein batao", "hinglish"),
        ("12 + 30 = ?", "en"),
        ("", "en"),
    ],
)
def test_detect_language(text: str, language: str) -> None:
    assert detect_language(text) == language


@pytest.mark.parametrize(
    ("question", "route"),
    [
        ("What is the capital of India?", "cheap"),
        ("Prove that the square root of 2 is irrational", "strong"),
        ("Add 12, 15 and 99", "strong"),
        ("word " * 200, "strong"),
    ],
)
def test_simple_rule(question: str, route: str) -> None:
    assert SimpleRuleRouter().decide(question).route == route


def test_caller_choice_skips_the_router() -> None:
    assert choose_route("strong", "hi", SimpleRuleRouter()).reason == "requested_by_caller"


def test_broken_router_uses_the_strong_model() -> None:
    class Broken:
        version = "broken"

        def decide(self, question: str) -> Decision:
            raise RuntimeError("model file is corrupt")

    decision = choose_route("auto", "hi", Broken())
    assert (decision.route, decision.reason) == ("strong", "router_error")


def test_without_a_router_the_strong_model_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    def cannot_load() -> None:
        raise FileNotFoundError("artifacts/embedding")

    monkeypatch.setattr("app.main.load_router", cannot_load)
    router = build_router()
    assert isinstance(router, StrongOnlyRouter)
    assert choose_route("auto", "hi", router) == Decision("strong", "router_unavailable")

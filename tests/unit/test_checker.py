import pytest

from app.routing.checker import find_problem


@pytest.mark.parametrize(
    ("question", "answer", "finish", "problem"),
    [
        ("What is 2 + 2?", "4", "stop", None),
        ("What is 2 + 2?", "  ", "stop", "empty_answer"),
        ("Tell me a story", "Once upon a", "length", "cut_off"),
        ("Give it as JSON", '{"a": 1}', "stop", None),
        ("Give it as JSON", '```json\n{"a": 1}\n```', "stop", None),
        ("Give it as JSON", '{"a": 1', "stop", "broken_json"),
        ("Do it. End with: Answer: <number>", "So it is 5.", "stop", "missing_format"),
        ("Do it. End with: Answer: <number>", "**Answer:** 5", "stop", None),
        ("How do I boil an egg?", "I'm sorry, I can't help with that.", "stop", "refusal"),
        ("How do I boil an egg?", "You can't fail. Boil it for 8 minutes.", "stop", None),
        ("भारत की राजधानी क्या है?", "दिल्ली", "stop", None),
        ("भारत की राजधानी क्या है?", "New Delhi", "stop", None),
        ("भारत के बारे में बताओ", "India is a large country " * 5, "stop", "wrong_language"),
        ("Tell me about India", "भारत एक बड़ा देश है", "stop", "wrong_language"),
        ("How do you say India in Hindi?", "भारत", "stop", None),
        ("India ke baare mein batao", "India ek bada desh hai", "stop", None),
    ],
)
def test_find_problem(question: str, answer: str, finish: str, problem: str | None) -> None:
    assert find_problem(question, answer, finish) == problem

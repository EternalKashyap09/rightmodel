"""Estimated cost at published list prices."""

from decimal import Decimal

from app.core.settings import ModelsConfig, ModelSpec
from app.providers.base import Message, Usage

MILLION = Decimal(1_000_000)


def cost_usd(spec: ModelSpec, usage: Usage) -> Decimal:
    return (
        usage.prompt_tokens * spec.input_usd_per_million
        + usage.completion_tokens * spec.output_usd_per_million
    ) / MILLION


def estimate_tokens(text: str) -> int:
    """Rough count, used only when a provider gave none (for example, a stream cut short).

    English averages about 4 characters per token. Hindi script needs more tokens.
    """
    ascii_chars = sum(c.isascii() for c in text)
    return -(-ascii_chars // 4) + -(-(len(text) - ascii_chars) // 2)


def worst_case_usd(models: ModelsConfig, messages: list[Message], max_tokens: int) -> Decimal:
    """The most a request can cost: both models are called and both write the longest answer.

    A token is at least one byte, so the byte count is a safe upper limit for the question. The
    extra 50 tokens a message cover the markers that providers put around each one.
    """
    prompt = sum(len(m["content"].encode()) + 50 for m in messages)
    return sum(
        (cost_usd(spec, Usage(prompt, max_tokens)) for spec in models.models.values()), Decimal(0)
    )


def estimate_usage(messages: list[Message], answer: str) -> Usage:
    prompt = sum(estimate_tokens(m["content"]) for m in messages)
    return Usage(prompt, estimate_tokens(answer), estimated=True)

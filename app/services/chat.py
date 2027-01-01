"""The chat pipeline: pick a model, call it, fall back if it is down, record what happened."""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from decimal import Decimal

from app.core.errors import AppError
from app.core.metrics import Metrics
from app.core.security import keyed_hash
from app.core.settings import ModelsConfig, Role
from app.db.models import ModelCall, RequestRecord
from app.db.session import SessionMaker
from app.providers.base import (
    Message,
    Provider,
    ProviderError,
    ProviderReply,
    ProviderRequest,
    StreamChunk,
    Usage,
)
from app.providers.retry import RetryPolicy, call_with_retries
from app.routing.checker import find_problem
from app.routing.features import detect_language
from app.routing.policy import Decision, RequestedModel, Router, choose_route
from app.services.cache import AnswerCache, CachedAnswer
from app.services.cost import cost_usd, estimate_usage, worst_case_usd
from app.services.limits import Limits, Reservation

log = logging.getLogger(__name__)

NO_USAGE = Usage(0, 0)


@dataclass(frozen=True)
class ChatInput:
    requested: RequestedModel
    messages: list[Message]
    temperature: float
    max_tokens: int

    @property
    def question(self) -> str:
        return self.messages[-1]["content"]

    def for_provider(self) -> ProviderRequest:
        return ProviderRequest(self.messages, self.temperature, self.max_tokens)


@dataclass(frozen=True)
class Caller:
    """Who is asking, and what they may spend in a day."""

    key_id: uuid.UUID
    daily_budget_usd: Decimal


@dataclass(frozen=True)
class CallRecord:
    role: Role
    model: str
    purpose: str
    usage: Usage
    latency_ms: int
    cost_usd: Decimal
    status: str


@dataclass
class Trace:
    """Everything we learn about one request while handling it."""

    request_id: uuid.UUID
    caller: Caller
    chat: ChatInput
    decision: Decision
    router_version: str
    started: float = field(default_factory=time.perf_counter)
    served_by: Role | None = None
    reason: str = ""
    escalated: bool = False
    degraded: bool = False
    streamed: bool = False
    status: str = "ok"
    cached: Usage | None = None  # The tokens of a saved answer, when one was used.
    reservation: Reservation | None = None
    answer_chars: int = 0
    calls: list[CallRecord] = field(default_factory=list)

    @property
    def latency_ms(self) -> int:
        return elapsed_ms(self.started)

    @property
    def route(self) -> Role:
        return self.served_by or self.decision.route

    @property
    def cost(self) -> Decimal:
        return sum((c.cost_usd for c in self.calls), Decimal(0))


@dataclass(frozen=True)
class RouteInfo:
    request_id: str
    route: Role
    reason: str
    p_cheap_ok: float | None
    escalated: bool
    degraded: bool
    cache_hit: bool
    latency_ms: int
    estimated_cost_usd: float
    estimated_saving_usd: float


@dataclass(frozen=True)
class ChatResult:
    text: str
    finish_reason: str
    model: str
    usage: Usage
    info: RouteInfo


def elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


class ChatService:
    def __init__(
        self,
        providers: dict[Role, Provider],
        models: ModelsConfig,
        router: Router,
        sessions: SessionMaker,
        hash_secret: str,
        limits: Limits,
        cache: AnswerCache,
        metrics: Metrics,
        retry: RetryPolicy | None = None,
    ) -> None:
        self.providers = providers
        self.models = models
        self.router = router
        self.sessions = sessions
        self.hash_secret = hash_secret
        self.limits = limits
        self.cache = cache
        self.metrics = metrics
        self.retry = retry or RetryPolicy()

    # --- Public entry points ---

    async def complete(self, chat: ChatInput, caller: Caller, request_id: uuid.UUID) -> ChatResult:
        trace = await self._start(chat, caller, request_id)
        cache_name = self._cache_name(trace)
        if cache_name and (saved := await self.cache.get(cache_name)):
            return await self._from_cache(trace, saved)
        await self._reserve(trace)
        try:
            role, reply = await self._first_available(trace)
            if chat.requested == "auto" and role == "cheap" and not trace.degraded:
                role, reply = await self._escalate_if_bad(trace, reply)
            trace.answer_chars = len(reply.text)
        finally:
            await self.record(trace)
        if cache_name and not trace.degraded:
            tokens = (reply.usage.prompt_tokens, reply.usage.completion_tokens)
            await self.cache.put(
                cache_name, CachedAnswer(reply.text, reply.finish_reason, role, *tokens)
            )
        return ChatResult(
            reply.text,
            reply.finish_reason,
            self.models.models[role].name,
            reply.usage,
            self.info(trace),
        )

    async def open_stream(
        self, chat: ChatInput, caller: Caller, request_id: uuid.UUID
    ) -> "ChatStream":
        """Wait for the first piece of text, so that failures still get a proper HTTP status.

        Streams skip the cache and the answer checker.
        """
        trace = await self._start(chat, caller, request_id)
        trace.streamed = True
        await self._reserve(trace)
        first_role = trace.decision.route
        errors: list[ProviderError] = []
        for role in (first_role, other(first_role)):
            started = time.perf_counter()
            provider = self.providers[role]

            async def start(
                provider: Provider = provider,
            ) -> tuple[StreamChunk, AsyncIterator[StreamChunk]]:
                chunks = provider.stream(chat.for_provider())
                try:
                    return await anext(chunks), chunks
                except StopAsyncIteration:
                    raise ProviderError("server_error", "empty stream") from None

            try:
                first, rest = await call_with_retries(start, self.retry)
            except ProviderError as exc:
                errors.append(exc)
                self._note_failure(trace, role, started, exc)
                continue
            self._note_served(trace, role, fallback=bool(errors))
            return ChatStream(self, trace, role, first, rest, started)
        trace.status = "provider_error"
        await self.record(trace)
        raise unavailable(errors)

    # --- Steps ---

    async def _start(self, chat: ChatInput, caller: Caller, request_id: uuid.UUID) -> Trace:
        # Embedding a long question takes a while, so a thread keeps other requests moving.
        decision = await asyncio.to_thread(choose_route, chat.requested, chat.question, self.router)
        return Trace(
            request_id, caller, chat, decision, self.router.version, reason=decision.reason
        )

    def _cache_name(self, trace: Trace) -> str | None:
        chat = trace.chat
        if chat.temperature != 0 or not self.cache.ttl_seconds:
            return None
        versions = [self.models.version, self.router.version]
        return self.cache.name(
            trace.caller.key_id, chat.requested, chat.messages, chat.max_tokens, versions
        )

    async def _from_cache(self, trace: Trace, saved: CachedAnswer) -> ChatResult:
        trace.served_by = saved.role
        trace.cached = Usage(saved.prompt_tokens, saved.completion_tokens)
        trace.answer_chars = len(saved.text)
        await self.record(trace)
        model = self.models.models[saved.role].name
        return ChatResult(saved.text, saved.finish_reason, model, trace.cached, self.info(trace))

    async def _reserve(self, trace: Trace) -> None:
        worst = worst_case_usd(self.models, trace.chat.messages, trace.chat.max_tokens)
        trace.reservation = await self.limits.reserve(
            str(trace.caller.key_id), trace.caller.daily_budget_usd, worst
        )

    async def _escalate_if_bad(
        self, trace: Trace, reply: ProviderReply
    ) -> tuple[Role, ProviderReply]:
        """Ask the strong model once if the cheap answer shows a clear problem."""
        problem = find_problem(trace.chat.question, reply.text, reply.finish_reason)
        if problem is None:
            return "cheap", reply
        started = time.perf_counter()
        try:
            better = await call_with_retries(
                lambda: self.providers["strong"].complete(trace.chat.for_provider()), self.retry
            )
        except ProviderError as exc:
            self._note_failure(trace, "strong", started, exc, "escalation")
            trace.reason = f"checker_{problem}_strong_model_unavailable"
            trace.degraded = True
            return "cheap", reply
        self.note_call(trace, "strong", better.usage, started, "ok", "escalation")
        trace.served_by = "strong"
        trace.escalated = True
        trace.reason = f"checker_{problem}"
        return "strong", better

    async def _first_available(self, trace: Trace) -> tuple[Role, ProviderReply]:
        """Call the chosen model, or the other one if the chosen one is down."""
        first_role = trace.decision.route
        errors: list[ProviderError] = []
        for role in (first_role, other(first_role)):
            started = time.perf_counter()
            provider = self.providers[role]

            async def call(provider: Provider = provider) -> ProviderReply:
                return await provider.complete(trace.chat.for_provider())

            try:
                reply = await call_with_retries(call, self.retry)
            except ProviderError as exc:
                errors.append(exc)
                self._note_failure(trace, role, started, exc)
                continue
            self.note_call(trace, role, reply.usage, started, "ok")
            self._note_served(trace, role, fallback=bool(errors))
            return role, reply
        trace.status = "provider_error"
        raise unavailable(errors)

    def _note_served(self, trace: Trace, role: Role, *, fallback: bool) -> None:
        trace.served_by = role
        if fallback:
            trace.reason = f"{other(role)}_model_unavailable"
            trace.degraded = role == "cheap"

    def _note_failure(
        self,
        trace: Trace,
        role: Role,
        started: float,
        exc: ProviderError,
        purpose: str | None = None,
    ) -> None:
        log.warning(
            "provider unavailable",
            extra={"fields": {"role": role, "kind": exc.kind, "detail": exc.detail}},
        )
        self.metrics.add("rightmodel_provider_failures_total", role=role, kind=exc.kind)
        self.note_call(trace, role, NO_USAGE, started, exc.kind, purpose)

    def note_call(
        self,
        trace: Trace,
        role: Role,
        usage: Usage,
        started: float,
        status: str,
        purpose: str | None = None,
    ) -> None:
        spec = self.models.models[role]
        purpose = purpose or ("answer" if role == trace.decision.route else "fallback")
        trace.calls.append(
            CallRecord(
                role, spec.name, purpose, usage, elapsed_ms(started), cost_usd(spec, usage), status
            )
        )

    # --- Results ---

    def saving(self, trace: Trace) -> Decimal:
        """Estimated strong-model cost for the same tokens, minus what we spent.

        The strong model might have written a longer or shorter answer, so in live traffic
        this can only be an estimate. It is negative when extra calls cost more.
        """
        if trace.cached:
            return cost_usd(self.models.models["strong"], trace.cached)
        answered = [c for c in trace.calls if c.role == trace.served_by]
        if not answered:
            return -trace.cost
        return cost_usd(self.models.models["strong"], answered[-1].usage) - trace.cost

    def info(self, trace: Trace) -> RouteInfo:
        return RouteInfo(
            request_id=str(trace.request_id),
            route=trace.route,
            reason=trace.reason,
            p_cheap_ok=trace.decision.p_cheap_ok,
            escalated=trace.escalated,
            degraded=trace.degraded,
            cache_hit=trace.cached is not None,
            latency_ms=trace.latency_ms,
            estimated_cost_usd=float(trace.cost),
            estimated_saving_usd=float(self.saving(trace)),
        )

    async def record(self, trace: Trace) -> None:
        """Correct the budget, count the request and save it. A failure here loses no answer."""
        if trace.reservation:
            await self.limits.settle(trace.reservation, trace.cost)
            trace.reservation = None
        self._count(trace)
        question = trace.chat.question
        row = RequestRecord(
            id=trace.request_id,
            api_key_id=trace.caller.key_id,
            language=detect_language(question),
            route=trace.route,
            reason=trace.reason,
            p_cheap_ok=trace.decision.p_cheap_ok,
            escalated=trace.escalated,
            degraded=trace.degraded,
            cache_hit=trace.cached is not None,
            streamed=trace.streamed,
            status=trace.status,
            latency_ms=trace.latency_ms,
            estimated_cost_usd=trace.cost,
            estimated_saving_usd=self.saving(trace),
            router_version=trace.router_version,
            prompt_hash=keyed_hash(self.hash_secret, "prompt", question),
            prompt_chars=sum(len(m["content"]) for m in trace.chat.messages),
            answer_chars=trace.answer_chars,
        )
        calls = [
            ModelCall(
                request_id=trace.request_id,
                model=c.model,
                purpose=c.purpose,
                prompt_tokens=c.usage.prompt_tokens,
                completion_tokens=c.usage.completion_tokens,
                tokens_estimated=c.usage.estimated,
                latency_ms=c.latency_ms,
                estimated_cost_usd=c.cost_usd,
                status=c.status,
            )
            for c in trace.calls
        ]
        try:
            async with self.sessions.begin() as session:
                session.add(row)
                await session.flush()
                session.add_all(calls)
        except Exception:
            log.exception("could not save the request record")

    def _count(self, trace: Trace) -> None:
        add = self.metrics.add
        add("rightmodel_requests_total", route=trace.route, status=trace.status)
        add("rightmodel_cost_usd_total", float(trace.cost))
        if trace.escalated:
            add("rightmodel_escalations_total")
        if trace.cached:
            add("rightmodel_cache_hits_total")
        self.metrics.observe_latency(trace.latency_ms / 1000)


class ChatStream:
    """One open stream. Call `finish` exactly once, even if the reader leaves early."""

    def __init__(
        self,
        service: ChatService,
        trace: Trace,
        role: Role,
        first: StreamChunk,
        rest: AsyncIterator[StreamChunk],
        started: float,
    ) -> None:
        self._service = service
        self._role = role
        self._first = first
        self._rest = rest
        self._started = started
        self._parts: list[str] = []
        self._usage: Usage | None = None
        self._call_status = "client_disconnected"
        self._noted = False
        self.trace = trace
        self.model = service.models.models[role].name
        self.finish_reason = "stop"
        self.failed = False
        trace.status = "client_disconnected"  # Replaced when the stream reaches its end.

    async def text(self) -> AsyncIterator[str]:
        try:
            if piece := self._take(self._first):
                yield piece
            async for chunk in self._rest:
                if piece := self._take(chunk):
                    yield piece
            self._call_status = self.trace.status = "ok"
        except ProviderError as exc:
            # Text was already sent, so switching to the other model is no longer possible.
            log.warning("stream broke", extra={"fields": {"kind": exc.kind, "detail": exc.detail}})
            self.failed = True
            self._call_status = exc.kind
            self.trace.status = "provider_error"
        self._note_call()

    def _take(self, chunk: StreamChunk) -> str:
        self._usage = chunk.usage or self._usage
        self.finish_reason = chunk.finish_reason or self.finish_reason
        if chunk.text:
            self._parts.append(chunk.text)
        return chunk.text

    def _note_call(self) -> None:
        if self._noted:
            return
        self._noted = True
        answer = "".join(self._parts)
        self.trace.answer_chars = len(answer)
        self._service.note_call(
            self.trace, self._role, self.usage, self._started, self._call_status
        )

    @property
    def usage(self) -> Usage:
        return self._usage or estimate_usage(self.trace.chat.messages, "".join(self._parts))

    def info(self) -> RouteInfo:
        return self._service.info(self.trace)

    async def finish(self) -> None:
        self._note_call()
        aclose = getattr(self._rest, "aclose", None)
        if aclose is not None:
            await aclose()  # Stops the provider from generating (and billing) unread text.
        await self._service.record(self.trace)


def other(role: Role) -> Role:
    return "strong" if role == "cheap" else "cheap"


def unavailable(errors: list[ProviderError]) -> AppError:
    if errors[-1].kind == "timeout":
        return AppError(504, "provider_timeout", "The AI providers took too long to answer.")
    return AppError(502, "provider_unavailable", "The AI providers are unavailable right now.")

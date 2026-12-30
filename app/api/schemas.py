"""Request and response bodies: the part of the OpenAI chat format that we support."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.routing.policy import RequestedModel

MAX_TOTAL_CHARS = 32_000


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: Annotated[str, StringConstraints(min_length=1, max_length=MAX_TOTAL_CHARS)]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: RequestedModel
    messages: list[ChatMessage] = Field(min_length=1, max_length=50)
    temperature: float = Field(default=1.0, ge=0, le=2)
    max_tokens: int = Field(default=1024, ge=1, le=4096)
    stream: bool = False

    @model_validator(mode="after")
    def check_messages(self) -> Self:
        if self.messages[-1].role != "user" or not self.messages[-1].content.strip():
            raise ValueError("the last message must be a non-empty message from the user")
        if sum(len(m.content) for m in self.messages) > MAX_TOTAL_CHARS:
            raise ValueError(f"messages are longer than {MAX_TOTAL_CHARS} characters in total")
        return self


class AnswerMessage(BaseModel):
    role: Literal["assistant"] = "assistant"
    content: str


class Choice(BaseModel):
    index: int = 0
    message: AnswerMessage
    finish_reason: str


class UsageOut(BaseModel):
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class RightModelInfo(BaseModel):
    """Why this model answered. Costs are estimates at published list prices."""

    model_config = ConfigDict(from_attributes=True)

    request_id: str
    route: Literal["cheap", "strong"]
    reason: str
    p_cheap_ok: float | None
    escalated: bool
    degraded: bool
    cache_hit: bool
    latency_ms: int
    estimated_cost_usd: float
    estimated_saving_usd: float


class ChatResponse(BaseModel):
    id: str
    object: Literal["chat.completion"] = "chat.completion"
    created: int
    model: str
    choices: list[Choice]
    usage: UsageOut
    rightmodel: RightModelInfo


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str


class ErrorResponse(BaseModel):
    error: ErrorDetail

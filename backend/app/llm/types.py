"""Provider-neutral message, tool and response types."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, Field


def _as_fraction(v: Any) -> Any:
    """Accept a percentage (some models answer 85, 100 or "85%"): scale to 0-1."""
    if isinstance(v, str):
        text = v.strip().rstrip("%").strip()
        try:
            v = float(text)
        except ValueError:
            return v
    if isinstance(v, int | float) and not isinstance(v, bool) and 1 < v <= 100:
        return v / 100
    return v


#: A confidence written by a model.
Fraction = Annotated[float, BeforeValidator(_as_fraction), Field(ge=0, le=1)]


class Role(StrEnum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ImageInput(BaseModel):
    """An image for vision models (a scanned ID, a photo of a bill)."""

    media_type: str  # image/png | image/jpeg
    data_b64: str


class ChatMessage(BaseModel):
    role: Role
    content: str = ""
    images: list[ImageInput] = Field(default_factory=list)
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None  # for role=tool
    name: str | None = None  # tool name, for role=tool
    # Provider-native assistant output (thinking blocks, reasoning items) kept so a
    # multi-turn tool loop can replay it unchanged to the same provider.
    provider_raw: Any | None = None
    provider_raw_source: str | None = None

    @classmethod
    def system(cls, content: str) -> ChatMessage:
        return cls(role=Role.SYSTEM, content=content)

    @classmethod
    def user(cls, content: str, images: list[ImageInput] | None = None) -> ChatMessage:
        return cls(role=Role.USER, content=content, images=images or [])

    @classmethod
    def tool_result(cls, call: ToolCall, content: str) -> ChatMessage:
        return cls(role=Role.TOOL, content=content, tool_call_id=call.id, name=call.name)


class ToolSpec(BaseModel):
    """A tool the model may call. ``kind`` drives approval rules (AX-3)."""

    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema for the arguments
    kind: Literal["read", "write"] = "read"


class ResponseFormat(BaseModel):
    """Ask for JSON matching a schema (NF-3)."""

    name: str
    json_schema: dict[str, Any]


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cached_input_tokens=self.cached_input_tokens + other.cached_input_tokens,
        )


class ChatRequest(BaseModel):
    model: str
    messages: list[ChatMessage]
    tools: list[ToolSpec] = Field(default_factory=list)
    response_format: ResponseFormat | None = None
    max_output_tokens: int = 4096


class ChatResponse(BaseModel):
    provider: str
    model: str
    text: str = ""
    tool_calls: list[ToolCall] = Field(default_factory=list)
    stop_reason: str | None = None
    usage: Usage = Field(default_factory=Usage)
    cost_usd: float | None = None  # None when no price is configured for the model
    latency_ms: float = 0.0
    cached: bool = False
    assistant_message: ChatMessage | None = None

    def to_assistant_message(self) -> ChatMessage:
        """The message to append to history before sending tool results back."""
        if self.assistant_message is not None:
            return self.assistant_message
        return ChatMessage(role=Role.ASSISTANT, content=self.text, tool_calls=self.tool_calls)

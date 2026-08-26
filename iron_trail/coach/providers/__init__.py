"""Provider abstraction — base protocol all coach LLM providers implement.

A provider takes a list of OpenAI-style chat messages and returns the
assistant's text response. The Coach module never reaches outside this
abstraction, which lets us swap in mock/real/test providers freely.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol


Role = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class Message:
    role: Role
    content: str


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int
    output_tokens: int


class Provider(Protocol):
    """Synchronous interface for a chat-completion-style LLM call."""

    name: str
    last_usage: TokenUsage | None

    def chat(self, messages: list[Message], *, timeout: float = 120.0) -> str:
        """Send messages, return the assistant's reply text."""
        ...


def chat_with_effort(
    provider: Any,
    messages: list[Message],
    *,
    timeout: float = 120.0,
    reasoning_effort: str | None = None,
) -> str:
    """Call a provider, asking for a reasoning effort only if it accepts one.

    Effort is a per-call cost lever on the hosted model and meaningless to the
    mock and Copilot providers. Passing it unconditionally would break local
    mode, which is the default mode, so the capability is declared rather than
    assumed.
    """
    if reasoning_effort and getattr(provider, "supports_reasoning_effort", False):
        return provider.chat(messages, timeout=timeout, reasoning_effort=reasoning_effort)
    return provider.chat(messages, timeout=timeout)

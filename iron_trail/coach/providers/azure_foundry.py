"""Managed-identity provider for Azure OpenAI models in Microsoft Foundry."""
from __future__ import annotations

import os
import threading
from typing import Any

from ... import runtime
from ...cloud_storage import azure_credential
from .. import models
from . import Message, TokenUsage


class EmptyAssistantResponseError(RuntimeError):
    """Raised when Foundry completes a request without assistant text."""


class AzureFoundryProvider:
    name = "azure-foundry"

    def __init__(
        self,
        *,
        endpoint: str | None = None,
        deployment: str | None = None,
        api_version: str | None = None,
        max_output_tokens: int | None = None,
        reasoning_effort: str | None = None,
        max_retries: int | None = None,
        client: Any | None = None,
    ) -> None:
        self.endpoint = endpoint or os.environ.get("IRONTRAIL_AZURE_OPENAI_ENDPOINT", "")
        self.deployment = deployment or os.environ.get(
            "IRONTRAIL_AZURE_OPENAI_DEPLOYMENT", ""
        )
        self.api_version = api_version or os.environ.get(
            "IRONTRAIL_AZURE_OPENAI_API_VERSION", "2025-04-01-preview"
        )
        self.max_output_tokens = max_output_tokens or runtime.env_int(
            "IRONTRAIL_AI_MAX_OUTPUT_TOKENS", 1200, minimum=1
        )
        configured_reasoning = (
            reasoning_effort
            if reasoning_effort is not None
            else os.environ.get("IRONTRAIL_AI_REASONING_EFFORT", "")
        )
        self.reasoning_effort = configured_reasoning.strip() or None
        self.max_retries = (
            max_retries
            if max_retries is not None
            else runtime.env_int("IRONTRAIL_AI_MAX_RETRIES", 2, minimum=0)
        )
        if not self.endpoint:
            raise runtime.ConfigurationError("IRONTRAIL_AZURE_OPENAI_ENDPOINT is required")
        if not self.deployment:
            raise runtime.ConfigurationError("IRONTRAIL_AZURE_OPENAI_DEPLOYMENT is required")

        self._client = client or self._build_client()
        self._lock = threading.Lock()
        self.last_usage: TokenUsage | None = None
        self.last_request_id: str | None = None
        self.last_response_id: str | None = None

    @property
    def supports_reasoning_effort(self) -> bool:
        """Whether this deployment's effort may be varied per call.

        Support is a property of the model, not of this class. Claude and the
        gpt-4.1 models have no such field at all, and the gpt-5 models pin
        'minimal' because anything higher burns their whole output budget and
        returns no assistant text. Both are configured with an effort this
        provider must not override, so the deployment's own setting decides.
        """
        return (self.reasoning_effort or "") in models.PER_CALL_REASONING_EFFORTS

    def chat(
        self,
        messages: list[Message],
        *,
        timeout: float = 120.0,
        reasoning_effort: str | None = None,
    ) -> str:
        if reasoning_effort is not None:
            reasoning_effort = reasoning_effort.strip()
            if reasoning_effort not in models.PER_CALL_REASONING_EFFORTS:
                supported = ", ".join(sorted(models.PER_CALL_REASONING_EFFORTS))
                raise ValueError(
                    f"reasoning_effort must be one of: {supported}; xhigh is not enabled"
                )
        request_messages = [
            {"role": message.role, "content": message.content} for message in messages
        ]
        with self._lock:
            self.last_usage = None
            self.last_request_id = None
            self.last_response_id = None
            request: dict[str, Any] = {
                "model": self.deployment,
                "messages": request_messages,
                "max_completion_tokens": self.max_output_tokens,
            }
            effective_reasoning_effort = (
                self.reasoning_effort if reasoning_effort is None else reasoning_effort
            )
            if effective_reasoning_effort:
                request["reasoning_effort"] = effective_reasoning_effort
            response = self._client.with_options(timeout=timeout).chat.completions.create(
                **request
            )
            self.last_request_id = _string_attribute(response, "_request_id")
            self.last_response_id = _string_attribute(response, "id")
            usage = response.usage
            if usage is not None:
                self.last_usage = TokenUsage(
                    input_tokens=int(usage.prompt_tokens or 0),
                    output_tokens=int(usage.completion_tokens or 0),
                )
            if not response.choices or not response.choices[0].message.content:
                raise EmptyAssistantResponseError(
                    "No assistant message returned from Microsoft Foundry."
                )
            return response.choices[0].message.content

    def _build_client(self) -> Any:
        from azure.identity import get_bearer_token_provider
        from openai import AzureOpenAI

        token_provider = get_bearer_token_provider(
            azure_credential(),
            "https://cognitiveservices.azure.com/.default",
        )
        return AzureOpenAI(
            azure_endpoint=self.endpoint,
            api_version=self.api_version,
            azure_ad_token_provider=token_provider,
            max_retries=self.max_retries,
        )


def _string_attribute(value: Any, name: str) -> str | None:
    attribute = getattr(value, name, None)
    return str(attribute) if attribute else None

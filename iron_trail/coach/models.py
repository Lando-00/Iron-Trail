"""Per-model Coach configuration.

A single global price pair silently mis-bills as soon as more than one model is
in play — the spread across the catalogue is 40x on input — so pricing, and the
reasoning-effort each model actually accepts, live here per deployment.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from .. import runtime


@dataclass(frozen=True)
class ModelProfile:
    """Everything that varies per deployment."""

    deployment: str
    input_eur_per_million: float
    output_eur_per_million: float
    reasoning_effort: str | None = None


# USD per million tokens, treated as EUR at parity like the original defaults.
# reasoning_effort is not cosmetic and is not portable between models:
#   gpt-5.6-luna accepts only 'none', 'low', 'medium', 'high', 'xhigh' — it
#     returns 400 for 'minimal', which the gpt-5 models use.
#   the gpt-5 reasoning models burn their whole output budget without 'minimal'
#     and then return no assistant text at all.
# Reasoning tokens are billed as output, so effort is a real cost lever:
# measured on luna, high costs ~1.8x low per call.
MODEL_CATALOG: dict[str, ModelProfile] = {
    "gpt-5-mini": ModelProfile("gpt-5-mini", 0.25, 2.00, "minimal"),
    "gpt-5-nano": ModelProfile("gpt-5-nano", 0.05, 0.40, "minimal"),
    "gpt-5.6-luna": ModelProfile("gpt-5.6-luna", 1.00, 6.00, "high"),
    "gpt-4.1-mini": ModelProfile("gpt-4.1-mini", 0.40, 1.60, None),
    "gpt-4.1-nano": ModelProfile("gpt-4.1-nano", 0.10, 0.40, None),
    "claude-haiku-4-5": ModelProfile("claude-haiku-4-5", 1.00, 5.00, None),
    "claude-sonnet-5": ModelProfile("claude-sonnet-5", 2.00, 10.00, None),
}

# Rejected with 400 by gpt-5.6-luna; kept so tests can assert we never send them.
LUNA_SUPPORTED_EFFORTS = ("none", "low", "medium", "high", "xhigh")

# What a single call may ask for. `xhigh` is deliberately excluded: reasoning
# tokens draw from the same output budget as the reply, and this repository has
# three separate records of reasoning consuming the whole budget and returning
# no assistant text — a failure that still bills. Raising effort without raising
# the ceiling is a measured experiment, not a default.
PER_CALL_REASONING_EFFORTS = frozenset(
    effort for effort in LUNA_SUPPORTED_EFFORTS if effort != "xhigh"
)

REVIEW_DEPLOYMENT_ENV = "IRONTRAIL_AI_REVIEW_DEPLOYMENT"
CHAT_DEPLOYMENT_ENV = "IRONTRAIL_AI_CHAT_DEPLOYMENT"
FALLBACK_DEPLOYMENT_ENV = "IRONTRAIL_AZURE_OPENAI_DEPLOYMENT"


def resolve_profile(kind_value: str, environ: Mapping[str, str] | None = None) -> ModelProfile:
    """Profile for a call kind: per-kind override, else the shared deployment.

    An unknown deployment still works — it falls back to the legacy global
    price envs so a newly deployed model bills conservatively rather than
    silently costing nothing.
    """
    env = environ if environ is not None else os.environ
    specific = REVIEW_DEPLOYMENT_ENV if kind_value == "review" else CHAT_DEPLOYMENT_ENV
    deployment = (env.get(specific) or env.get(FALLBACK_DEPLOYMENT_ENV) or "").strip()
    if not deployment:
        raise runtime.ConfigurationError(
            f"{specific} or {FALLBACK_DEPLOYMENT_ENV} is required"
        )

    known = MODEL_CATALOG.get(deployment)
    if known is not None:
        return known

    return ModelProfile(
        deployment=deployment,
        input_eur_per_million=runtime.env_float(
            "IRONTRAIL_AI_INPUT_EUR_PER_MILLION", 0.25, minimum=0.0, environ=env
        ),
        output_eur_per_million=runtime.env_float(
            "IRONTRAIL_AI_OUTPUT_EUR_PER_MILLION", 2.0, minimum=0.0, environ=env
        ),
        reasoning_effort=(env.get("IRONTRAIL_AI_REASONING_EFFORT", "").strip() or None),
    )

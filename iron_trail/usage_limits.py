"""Per-user and global limits for hosted Coach model calls."""
from __future__ import annotations

import logging
import os
import threading
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Protocol

import streamlit as st

from . import runtime
from .cloud_storage import azure_table_client
from .coach.providers import Message, Provider, TokenUsage, chat_with_effort

if TYPE_CHECKING:
    from .coach.models import ModelProfile

_USAGE_STATE_ROW = "state"

logger = logging.getLogger(__name__)


class CallKind(StrEnum):
    REVIEW = "review"
    CHAT = "chat"


class UsageLimitExceeded(RuntimeError):
    """Raised before a call that would exceed an IronTrail usage limit."""


class UsageRepositoryError(RuntimeError):
    """Raised when the usage ledger is unavailable."""


@dataclass(frozen=True)
class UsagePolicy:
    review_daily: int = 3
    review_monthly: int = 30
    chat_daily: int = 45
    chat_monthly: int = 600
    max_input_tokens: int = 20_000
    max_output_tokens: int = 1_200
    global_monthly_cost_eur: float = 10.0
    input_eur_per_million: float = 0.25
    output_eur_per_million: float = 2.0
    reservation_ttl_seconds: int = 900

    def with_prices(self, input_eur_per_million: float, output_eur_per_million: float) -> UsagePolicy:
        """Same limits, different token prices — one policy per model."""
        return replace(
            self,
            input_eur_per_million=input_eur_per_million,
            output_eur_per_million=output_eur_per_million,
        )

    @classmethod
    def from_environment(cls) -> UsagePolicy:
        return cls(
            review_daily=runtime.env_int("IRONTRAIL_REVIEW_DAILY_LIMIT", 3, minimum=1),
            review_monthly=runtime.env_int(
                "IRONTRAIL_REVIEW_MONTHLY_LIMIT", 30, minimum=1
            ),
            chat_daily=runtime.env_int("IRONTRAIL_CHAT_DAILY_LIMIT", cls.chat_daily, minimum=1),
            chat_monthly=runtime.env_int(
                "IRONTRAIL_CHAT_MONTHLY_LIMIT", cls.chat_monthly, minimum=1
            ),
            max_input_tokens=runtime.env_int(
                "IRONTRAIL_AI_MAX_INPUT_TOKENS", 20_000, minimum=1
            ),
            max_output_tokens=runtime.env_int(
                "IRONTRAIL_AI_MAX_OUTPUT_TOKENS", 1_200, minimum=1
            ),
            global_monthly_cost_eur=runtime.env_float(
                "IRONTRAIL_AI_MONTHLY_CAP_EUR", 10.0, minimum=0.01
            ),
            input_eur_per_million=runtime.env_float(
                "IRONTRAIL_AI_INPUT_EUR_PER_MILLION", 0.25, minimum=0.0
            ),
            output_eur_per_million=runtime.env_float(
                "IRONTRAIL_AI_OUTPUT_EUR_PER_MILLION", 2.0, minimum=0.0
            ),
            reservation_ttl_seconds=runtime.env_int(
                "IRONTRAIL_AI_RESERVATION_TTL_SECONDS", 900, minimum=300
            ),
        )


@dataclass(frozen=True)
class UsageEvent:
    reservation_id: str
    month: str
    day: str
    user_id: str
    kind: CallKind
    status: str
    input_tokens: int
    output_tokens: int
    cost_eur: float
    created_at: datetime
    expires_at: datetime | None = None


@dataclass(frozen=True)
class UsageSnapshot:
    review_daily: int
    review_monthly: int
    chat_daily: int
    chat_monthly: int
    global_monthly_cost_eur: float

    def chat_questions_remaining(self, policy: UsagePolicy) -> int:
        """Conservative estimate: selection, optional repair, and answer."""
        remaining = min(policy.chat_daily - self.chat_daily, policy.chat_monthly - self.chat_monthly)
        return max(0, remaining // 3)


class UsageRepository(Protocol):
    def reserve(
        self,
        event: UsageEvent,
        *,
        policy: UsagePolicy,
        now: datetime,
    ) -> UsageEvent: ...

    def complete(
        self,
        reservation: UsageEvent,
        usage: TokenUsage,
        *,
        policy: UsagePolicy,
    ) -> UsageEvent: ...

    def fail(
        self,
        reservation: UsageEvent,
        usage: TokenUsage | None,
        *,
        policy: UsagePolicy,
    ) -> UsageEvent: ...

    def cancel(self, reservation: UsageEvent) -> None: ...

    def snapshot(self, user_id: str, current: date) -> UsageSnapshot: ...


class AzureUsageRepository:
    def __init__(self, table_client: Any) -> None:
        self._table = table_client

    @classmethod
    def from_environment(cls) -> AzureUsageRepository:
        table_name = os.environ.get("IRONTRAIL_USAGE_TABLE", "IronTrailUsage")
        return cls(azure_table_client(table_name))

    def reserve(
        self,
        event: UsageEvent,
        *,
        policy: UsagePolicy,
        now: datetime,
    ) -> UsageEvent:
        from azure.core import MatchConditions
        from azure.core.exceptions import AzureError
        from azure.data.tables import TableTransactionError, UpdateMode

        for _ in range(6):
            try:
                state = self._get_or_create_state(event.month)
                events = self._list_month(event.month)
                active, expired = _partition_active(events, now)
                _enforce_limits(active, event, policy)

                state_update = dict(state)
                state_update["version"] = int(state.get("version", 0)) + 1
                operations: list[tuple] = [
                    (
                        "update",
                        state_update,
                        {
                            "etag": _entity_etag(state),
                            "match_condition": MatchConditions.IfNotModified,
                            "mode": UpdateMode.REPLACE,
                        },
                    ),
                    ("create", _event_to_entity(event)),
                ]
                operations.extend(
                    ("delete", _event_to_entity(item)) for item in expired[:90]
                )
                self._table.submit_transaction(operations)
                return event
            except UsageLimitExceeded:
                raise
            except TableTransactionError as exc:
                if getattr(exc, "status_code", None) not in {409, 412}:
                    raise UsageRepositoryError("Unable to reserve AI usage.") from exc
            except AzureError as exc:
                if getattr(exc, "status_code", None) not in {409, 412}:
                    raise UsageRepositoryError("Unable to reserve AI usage.") from exc
        raise UsageRepositoryError("AI usage changed concurrently; retry the request.")

    def complete(
        self,
        reservation: UsageEvent,
        usage: TokenUsage,
        *,
        policy: UsagePolicy,
    ) -> UsageEvent:
        event = UsageEvent(
            reservation_id=reservation.reservation_id,
            month=reservation.month,
            day=reservation.day,
            user_id=reservation.user_id,
            kind=reservation.kind,
            status="completed",
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost_eur=token_cost_eur(usage.input_tokens, usage.output_tokens, policy),
            created_at=reservation.created_at,
        )
        self._replace_event(reservation, event)
        return event

    def fail(
        self,
        reservation: UsageEvent,
        usage: TokenUsage | None,
        *,
        policy: UsagePolicy,
    ) -> UsageEvent:
        """Record a call that failed but may already have been billed."""
        event = _failed_event(reservation, usage, policy)
        self._replace_event(reservation, event)
        return event

    def cancel(self, reservation: UsageEvent) -> None:
        from azure.core import MatchConditions
        from azure.core.exceptions import AzureError, ResourceNotFoundError
        from azure.data.tables import TableTransactionError, UpdateMode

        for _ in range(6):
            try:
                state = self._get_or_create_state(reservation.month)
                stored = self._table.get_entity(
                    reservation.month, reservation.reservation_id
                )
                if stored.get("status") == "completed":
                    return
                state_update = dict(state)
                state_update["version"] = int(state.get("version", 0)) + 1
                self._table.submit_transaction(
                    [
                        (
                            "update",
                            state_update,
                            {
                                "etag": _entity_etag(state),
                                "match_condition": MatchConditions.IfNotModified,
                                "mode": UpdateMode.REPLACE,
                            },
                        ),
                        (
                            "delete",
                            stored,
                            {
                                "etag": _entity_etag(stored),
                                "match_condition": MatchConditions.IfNotModified,
                            },
                        ),
                    ]
                )
                return
            except ResourceNotFoundError:
                return
            except TableTransactionError as exc:
                if getattr(exc, "status_code", None) not in {409, 412}:
                    raise UsageRepositoryError("Unable to release AI usage.") from exc
            except AzureError as exc:
                if getattr(exc, "status_code", None) not in {409, 412}:
                    raise UsageRepositoryError("Unable to release AI usage.") from exc
        raise UsageRepositoryError("Unable to release concurrent AI usage.")

    def snapshot(self, user_id: str, current: date) -> UsageSnapshot:
        now = datetime.now(UTC)
        try:
            events, _ = _partition_active(
                self._list_month(current.strftime("%Y-%m")),
                now,
            )
        except Exception as exc:
            if isinstance(exc, UsageRepositoryError):
                raise
            raise UsageRepositoryError("Unable to read AI usage.") from exc
        return _snapshot(events, user_id, current.isoformat())

    def _replace_event(self, reservation: UsageEvent, completed: UsageEvent) -> None:
        from azure.core import MatchConditions
        from azure.core.exceptions import AzureError, ResourceNotFoundError
        from azure.data.tables import TableTransactionError, UpdateMode

        for _ in range(6):
            try:
                state = self._get_or_create_state(reservation.month)
                stored = self._table.get_entity(
                    reservation.month, reservation.reservation_id
                )
                if stored.get("status") == "completed":
                    return
                state_update = dict(state)
                state_update["version"] = int(state.get("version", 0)) + 1
                self._table.submit_transaction(
                    [
                        (
                            "update",
                            state_update,
                            {
                                "etag": _entity_etag(state),
                                "match_condition": MatchConditions.IfNotModified,
                                "mode": UpdateMode.REPLACE,
                            },
                        ),
                        (
                            "update",
                            _event_to_entity(completed),
                            {
                                "etag": _entity_etag(stored),
                                "match_condition": MatchConditions.IfNotModified,
                                "mode": UpdateMode.REPLACE,
                            },
                        ),
                    ]
                )
                return
            except ResourceNotFoundError as exc:
                raise UsageRepositoryError("AI reservation no longer exists.") from exc
            except TableTransactionError as exc:
                if getattr(exc, "status_code", None) not in {409, 412}:
                    raise UsageRepositoryError("Unable to record AI usage.") from exc
            except AzureError as exc:
                if getattr(exc, "status_code", None) not in {409, 412}:
                    raise UsageRepositoryError("Unable to record AI usage.") from exc
        raise UsageRepositoryError("Unable to record concurrent AI usage.")

    def _get_or_create_state(self, month: str) -> Any:
        from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError

        try:
            return self._table.get_entity(month, _USAGE_STATE_ROW)
        except ResourceNotFoundError:
            try:
                self._table.create_entity(
                    {
                        "PartitionKey": month,
                        "RowKey": _USAGE_STATE_ROW,
                        "version": 0,
                    }
                )
            except ResourceExistsError:
                pass
            return self._table.get_entity(month, _USAGE_STATE_ROW)

    def _list_month(self, month: str) -> list[UsageEvent]:
        from azure.core.exceptions import AzureError

        try:
            entities = self._table.query_entities(f"PartitionKey eq '{month}'")
            return [
                _entity_to_event(entity)
                for entity in entities
                if entity["RowKey"] != _USAGE_STATE_ROW
            ]
        except AzureError as exc:
            raise UsageRepositoryError("Unable to read AI usage.") from exc


class InMemoryUsageRepository:
    def __init__(self) -> None:
        self.events: dict[str, UsageEvent] = {}
        self._lock = threading.Lock()

    def reserve(
        self,
        event: UsageEvent,
        *,
        policy: UsagePolicy,
        now: datetime,
    ) -> UsageEvent:
        with self._lock:
            month_events = [item for item in self.events.values() if item.month == event.month]
            active, expired = _partition_active(month_events, now)
            for item in expired:
                self.events.pop(item.reservation_id, None)
            _enforce_limits(active, event, policy)
            self.events[event.reservation_id] = event
            return event

    def complete(
        self,
        reservation: UsageEvent,
        usage: TokenUsage,
        *,
        policy: UsagePolicy,
    ) -> UsageEvent:
        with self._lock:
            event = UsageEvent(
                reservation_id=reservation.reservation_id,
                month=reservation.month,
                day=reservation.day,
                user_id=reservation.user_id,
                kind=reservation.kind,
                status="completed",
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cost_eur=token_cost_eur(
                    usage.input_tokens,
                    usage.output_tokens,
                    policy,
                ),
                created_at=reservation.created_at,
            )
            self.events[event.reservation_id] = event
            return event

    def fail(
        self,
        reservation: UsageEvent,
        usage: TokenUsage | None,
        *,
        policy: UsagePolicy,
    ) -> UsageEvent:
        with self._lock:
            event = _failed_event(reservation, usage, policy)
            self.events[event.reservation_id] = event
            return event

    def cancel(self, reservation: UsageEvent) -> None:
        with self._lock:
            self.events.pop(reservation.reservation_id, None)

    def snapshot(self, user_id: str, current: date) -> UsageSnapshot:
        with self._lock:
            active, _ = _partition_active(
                [
                    event
                    for event in self.events.values()
                    if event.month == current.strftime("%Y-%m")
                ],
                datetime.now(UTC),
            )
            return _snapshot(active, user_id, current.isoformat())


class UsageLimiter:
    def __init__(
        self,
        repository: UsageRepository,
        policy: UsagePolicy | None = None,
        *,
        clock=lambda: datetime.now(UTC),
    ) -> None:
        self.repository = repository
        self.policy = policy or UsagePolicy.from_environment()
        self.clock = clock

    def reserve(
        self,
        user_id: str,
        kind: CallKind,
        *,
        input_tokens: int,
        hold_seconds: int | None = None,
        policy: UsagePolicy | None = None,
    ) -> UsageEvent:
        active = policy or self.policy
        if input_tokens > active.max_input_tokens:
            raise UsageLimitExceeded("This request is too large for the hosted Coach.")
        now = self.clock()
        event = UsageEvent(
            reservation_id=uuid.uuid4().hex,
            month=now.strftime("%Y-%m"),
            day=now.date().isoformat(),
            user_id=user_id,
            kind=kind,
            status="reserved",
            input_tokens=input_tokens,
            output_tokens=active.max_output_tokens,
            cost_eur=token_cost_eur(
                input_tokens,
                active.max_output_tokens,
                active,
            ),
            created_at=now,
            expires_at=now
            + timedelta(
                seconds=max(
                    active.reservation_ttl_seconds,
                    hold_seconds or 0,
                )
            ),
        )
        return self.repository.reserve(event, policy=active, now=now)

    def complete(
        self,
        reservation: UsageEvent,
        usage: TokenUsage,
        *,
        policy: UsagePolicy | None = None,
    ) -> UsageEvent:
        return self.repository.complete(reservation, usage, policy=policy or self.policy)

    def fail(
        self,
        reservation: UsageEvent,
        usage: TokenUsage | None = None,
        *,
        policy: UsagePolicy | None = None,
    ) -> UsageEvent:
        return self.repository.fail(reservation, usage, policy=policy or self.policy)

    def cancel(self, reservation: UsageEvent) -> None:
        self.repository.cancel(reservation)

    def snapshot(self, user_id: str, today: date | None = None) -> UsageSnapshot:
        current = today or self.clock().date()
        return self.repository.snapshot(user_id, current)


class LimitedProvider:
    def __init__(
        self,
        provider: Provider,
        limiter: UsageLimiter,
        user_id: str,
        kind: CallKind,
        model: ModelProfile | None = None,
    ) -> None:
        self.provider = provider
        self.limiter = limiter
        self.user_id = user_id
        self.kind = kind
        self.name = provider.name
        self.model = model
        # Bill at this model's rates, not a single global pair.
        self.policy = (
            limiter.policy.with_prices(
                model.input_eur_per_million, model.output_eur_per_million
            )
            if model is not None
            else limiter.policy
        )
        self.last_usage: TokenUsage | None = None

    def check_chat_headroom(self) -> None:
        # Concurrent requests can change this snapshot. Every call still reserves separately.
        if not self.limiter.snapshot(self.user_id).chat_questions_remaining(self.policy):
            raise UsageLimitExceeded(
                "Not enough daily or monthly Coach allowance remains for a full question."
            )

    @property
    def supports_reasoning_effort(self) -> bool:
        """Declared by the wrapped provider — the ledger adds no capability."""
        return bool(getattr(self.provider, "supports_reasoning_effort", False))

    def chat(
        self,
        messages: list[Message],
        *,
        timeout: float = 120.0,
        reasoning_effort: str | None = None,
    ) -> str:
        input_tokens = estimate_tokens(messages)
        reservation = self.limiter.reserve(
            self.user_id,
            self.kind,
            input_tokens=input_tokens,
            hold_seconds=max(300, int(timeout) + 60),
            policy=self.policy,
        )
        try:
            response = chat_with_effort(
                self.provider,
                messages,
                timeout=timeout,
                reasoning_effort=reasoning_effort,
            )
        except Exception as exc:
            self._record_failure(reservation, exc)
            raise

        usage = self.provider.last_usage or TokenUsage(
            input_tokens=input_tokens,
            output_tokens=max(1, len(response) // 4),
        )
        self.last_usage = usage
        self.limiter.complete(reservation, usage, policy=self.policy)
        return response

    def _record_failure(self, reservation: UsageEvent, exc: BaseException) -> None:
        """Keep spend on the ledger unless the model provably never ran.

        Cancelling on every exception refunded calls Azure had already billed:
        a prompt that burns the whole completion budget on reasoning tokens
        returns no assistant text, and a client-side timeout still leaves the
        server generating. Both raise, and both cost money. Deleting the row
        gave back the user's allowance *and* removed the amount from the global
        monthly budget that is supposed to be the backstop.

        A bookkeeping error here must not replace the provider error the caller
        is about to see, so failures to record are logged and swallowed.
        """
        usage = getattr(self.provider, "last_usage", None)
        try:
            if usage is not None:
                # The provider reported real token counts, so this was billed.
                # Price it at this model's rates: recording a luna failure at
                # the global default understates the global cap by about 3x.
                self.limiter.fail(reservation, usage, policy=self.policy)
            elif is_pre_billing_error(exc):
                self.limiter.cancel(reservation)
            else:
                # Unknown outcome — assume it was billed and keep the
                # reservation's estimate. Erring the other way is what created
                # the hole.
                self.limiter.fail(reservation, None, policy=self.policy)
        except Exception:
            logger.exception(
                "could not record the outcome of reservation %s",
                reservation.reservation_id,
            )


@st.cache_resource(show_spinner=False)
def get_usage_repository() -> AzureUsageRepository:
    return AzureUsageRepository.from_environment()


def estimate_tokens(messages: list[Message]) -> int:
    characters = sum(len(message.content) for message in messages)
    return max(1, characters // 3 + len(messages) * 12)


def token_cost_eur(input_tokens: int, output_tokens: int, policy: UsagePolicy) -> float:
    return (
        input_tokens * policy.input_eur_per_million
        + output_tokens * policy.output_eur_per_million
    ) / 1_000_000


def _enforce_limits(
    active: list[UsageEvent],
    candidate: UsageEvent,
    policy: UsagePolicy,
) -> None:
    snapshot = _snapshot(active, candidate.user_id, candidate.day)
    daily_limit, monthly_limit = (
        (policy.review_daily, policy.review_monthly)
        if candidate.kind is CallKind.REVIEW
        else (policy.chat_daily, policy.chat_monthly)
    )
    daily_count = (
        snapshot.review_daily
        if candidate.kind is CallKind.REVIEW
        else snapshot.chat_daily
    )
    monthly_count = (
        snapshot.review_monthly
        if candidate.kind is CallKind.REVIEW
        else snapshot.chat_monthly
    )
    if daily_count >= daily_limit:
        raise UsageLimitExceeded("Your daily Coach allowance has been reached.")
    if monthly_count >= monthly_limit:
        raise UsageLimitExceeded("Your monthly Coach allowance has been reached.")
    if (
        snapshot.global_monthly_cost_eur + candidate.cost_eur
        > policy.global_monthly_cost_eur
    ):
        raise UsageLimitExceeded("The IronTrail Coach monthly budget has been reached.")


def _failed_event(
    reservation: UsageEvent,
    usage: TokenUsage | None,
    policy: UsagePolicy,
) -> UsageEvent:
    """A ledger row for a call that failed after it may have been billed.

    With real token counts the cost is exact; without them the reservation's
    estimate (the maximum the call could have cost) is kept, because guessing
    low is what lets a caller spend without being counted.
    """
    input_tokens = usage.input_tokens if usage is not None else reservation.input_tokens
    output_tokens = usage.output_tokens if usage is not None else reservation.output_tokens
    cost_eur = (
        token_cost_eur(input_tokens, output_tokens, policy)
        if usage is not None
        else reservation.cost_eur
    )
    return UsageEvent(
        reservation_id=reservation.reservation_id,
        month=reservation.month,
        day=reservation.day,
        user_id=reservation.user_id,
        kind=reservation.kind,
        status="failed",
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_eur=cost_eur,
        created_at=reservation.created_at,
    )


def is_pre_billing_error(exc: BaseException) -> bool:
    """True only for failures that provably never reached the model.

    These are rejections — bad configuration, a refused connection, an auth or
    quota rejection — where Azure never ran inference and so never billed.
    Anything else, including a client-side timeout, is treated as billed.

    A timeout deliberately does *not* qualify: the server keeps generating
    after the client gives up. ``APITimeoutError`` subclasses
    ``APIConnectionError`` in the OpenAI SDK, so it is checked first.
    """
    if isinstance(exc, runtime.ConfigurationError | UsageLimitExceeded):
        return True
    try:
        from openai import (
            APIConnectionError,
            APITimeoutError,
            AuthenticationError,
            BadRequestError,
            NotFoundError,
            PermissionDeniedError,
            RateLimitError,
        )
    except ImportError:
        return False
    if isinstance(exc, APITimeoutError):
        return False
    return isinstance(
        exc,
        APIConnectionError
        | AuthenticationError
        | BadRequestError
        | NotFoundError
        | PermissionDeniedError
        | RateLimitError,
    )


def _partition_active(
    events: list[UsageEvent],
    now: datetime,
) -> tuple[list[UsageEvent], list[UsageEvent]]:
    active: list[UsageEvent] = []
    expired: list[UsageEvent] = []
    for event in events:
        if (
            event.status == "reserved"
            and event.expires_at is not None
            and event.expires_at <= now
        ):
            expired.append(event)
        elif event.status in {"reserved", "completed", "failed"}:
            active.append(event)
    return active, expired


def _snapshot(events: list[UsageEvent], user_id: str, day: str) -> UsageSnapshot:
    user_events = [event for event in events if event.user_id == user_id]
    return UsageSnapshot(
        review_daily=sum(
            event.kind is CallKind.REVIEW and event.day == day for event in user_events
        ),
        review_monthly=sum(event.kind is CallKind.REVIEW for event in user_events),
        chat_daily=sum(
            event.kind is CallKind.CHAT and event.day == day for event in user_events
        ),
        chat_monthly=sum(event.kind is CallKind.CHAT for event in user_events),
        global_monthly_cost_eur=sum(event.cost_eur for event in events),
    )


def _event_to_entity(event: UsageEvent) -> dict[str, Any]:
    return {
        "PartitionKey": event.month,
        "RowKey": event.reservation_id,
        "costEur": event.cost_eur,
        "createdAt": event.created_at,
        "day": event.day,
        "expiresAt": event.expires_at,
        "inputTokens": event.input_tokens,
        "kind": event.kind.value,
        "outputTokens": event.output_tokens,
        "status": event.status,
        "userId": event.user_id,
    }


def _entity_to_event(entity: Any) -> UsageEvent:
    created_at = _as_utc(entity["createdAt"])
    expires_at = entity.get("expiresAt")
    return UsageEvent(
        reservation_id=str(entity["RowKey"]),
        month=str(entity["PartitionKey"]),
        day=str(entity["day"]),
        user_id=str(entity["userId"]),
        kind=CallKind(str(entity["kind"])),
        status=str(entity["status"]),
        input_tokens=int(entity["inputTokens"]),
        output_tokens=int(entity["outputTokens"]),
        cost_eur=float(entity["costEur"]),
        created_at=created_at,
        expires_at=_as_utc(expires_at) if expires_at else None,
    )


def _as_utc(value: Any) -> datetime:
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _entity_etag(entity: Any) -> str:
    metadata = getattr(entity, "metadata", None) or {}
    etag = metadata.get("etag") or entity.get("odata.etag")
    if not etag:
        raise UsageRepositoryError("AI usage state is missing concurrency metadata.")
    return str(etag)

from __future__ import annotations

import pytest

from iron_trail.coach.providers import Message
from iron_trail.coach.providers.mock import MockProvider


def test_scripted_replies_are_returned_in_order_and_counted() -> None:
    provider = MockProvider(["first reply", "second reply"])

    assert provider.chat([]) == "first reply"
    assert provider.chat([]) == "second reply"
    assert provider.call_count == 2


def test_exhausting_scripted_replies_fails_loudly() -> None:
    provider = MockProvider(["only reply"])

    assert provider.chat([]) == "only reply"

    with pytest.raises(RuntimeError, match="scripted replies exhausted"):
        provider.chat([])


def test_default_provider_keeps_weekly_and_monthly_stubs() -> None:
    provider = MockProvider()

    weekly = provider.chat([Message(role="system", content="weekly review")])
    monthly = provider.chat([Message(role="system", content="monthly review")])

    assert "## This Week" in weekly
    assert "## The Month In One Line" in monthly

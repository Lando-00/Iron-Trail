"""Coach — the AI Training Coach.

Generates weekly + monthly LLM-written reviews and offers an "ask your
data" chat. Reviews live inside the dashboard; exporting them to your
Obsidian vault (or downloading as Markdown / PDF) is one click away.
"""
from __future__ import annotations

import hashlib
import logging
import os
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from iron_trail import auth, runtime, sidebar, ui
from iron_trail.coach import chat as coach_chat
from iron_trail.coach import models, prompts, render, summary
from iron_trail.coach.export.vault import save_monthly_review, save_weekly_review
from iron_trail.coach.providers import Message
from iron_trail.coach.providers.mock import MockProvider
from iron_trail.usage_limits import (
    CallKind,
    LimitedProvider,
    UsageLimiter,
    UsageLimitExceeded,
    UsageRepositoryError,
    get_usage_repository,
)

ui.setup_page("Coach · IronTrail", "💬")
logger = logging.getLogger("iron_trail.coach.page")


with st.sidebar:
    df, source_label, body_weight = sidebar.render_data_source()


@st.cache_resource(show_spinner=False)
def _get_copilot_provider():
    # Cached so the Copilot CLI server isn't re-spawned on every Streamlit rerun.
    from iron_trail.coach.providers.copilot import CopilotProvider

    return CopilotProvider()


def _get_foundry_provider(profile):
    from iron_trail.coach.providers.azure_foundry import AzureFoundryProvider

    return AzureFoundryProvider(
        deployment=profile.deployment,
        # "" means "send no reasoning_effort" — passing None would let the
        # global IRONTRAIL_AI_REASONING_EFFORT leak in and 400 on models that
        # reject it (gpt-5.6-luna rejects 'minimal', Claude has no such field).
        reasoning_effort=profile.reasoning_effort or "",
    )


@st.cache_resource(show_spinner=False)
def _get_usage_limiter():
    return UsageLimiter(get_usage_repository())


def _render_pdf_export(md: str, *, label: str, title: str, slot: str) -> None:
    """Offer a PDF download, building it on click rather than on every rerun.

    Rendering a PDF is expensive and used to run on every script rerun, so
    simply opening the page paid for it repeatedly. The result is cached
    against a digest of the Markdown so regenerating a review invalidates it.
    """
    digest = hashlib.sha256(md.encode("utf-8")).hexdigest()
    cached = st.session_state.get(f"coach_pdf_{slot}")

    if cached and cached[0] == digest:
        st.download_button(
            "📄 PDF",
            data=cached[1],
            file_name=f"{label}.pdf",
            mime="application/pdf",
            use_container_width=True,
            key=f"dl_{slot}_pdf",
        )
        return

    if st.button("📄 Build PDF", use_container_width=True, key=f"build_{slot}_pdf"):
        from iron_trail.coach.export.pdf import markdown_to_pdf

        try:
            st.session_state[f"coach_pdf_{slot}"] = (digest, markdown_to_pdf(md, title=title))
        except Exception:
            logger.exception("PDF export failed")
            st.session_state[f"coach_pdf_{slot}"] = None
            st.error("PDF export is unavailable. Download the Markdown instead.")
        else:
            st.rerun()


def get_provider(kind: CallKind):
    if runtime.is_cloud():
        profile = models.resolve_profile(kind.value)
        return LimitedProvider(
            _get_foundry_provider(profile),
            _get_usage_limiter(),
            auth.current_user().user_id,
            kind,
            model=profile,
        )
    if os.environ.get("COACH_LLM", "").lower() == "mock":
        return MockProvider()
    return _get_copilot_provider()


def call_coach(messages: list[Message], kind: CallKind, timeout: float) -> str:
    return _guarded(lambda: get_provider(kind).chat(messages, timeout=timeout))


def ask_coach(user_input: str, history: list[tuple[str, str]], timeout: float) -> str:
    """One chat turn. The whole two-pass retrieval loop runs behind this."""
    return _guarded(
        lambda: coach_chat.answer_chat_turn(
            df,
            user_input,
            provider=get_provider(CallKind.CHAT),
            history=history,
            personality=st.session_state["coach_personality"],
            timeout=timeout,
        )
    )


def _guarded(run) -> str:
    try:
        return run()
    except UsageLimitExceeded as exc:
        st.warning(str(exc))
    except UsageRepositoryError:
        logger.exception("Coach usage ledger failed")
        st.error("The hosted Coach could not verify its usage allowance.")
    except Exception as exc:
        logger.exception("Coach provider call failed")
        if runtime.is_cloud():
            # A 429 is the model deployment's per-minute token budget, not an
            # outage, and it clears on its own — say so rather than implying
            # the Coach is broken.
            if type(exc).__name__ == "RateLimitError" or "429" in str(exc):
                st.warning(
                    "The Coach is at its per-minute limit. Wait a few seconds "
                    "and send that again."
                )
            else:
                st.error("The hosted Coach is temporarily unavailable.")
        else:
            st.error(f"Coach call failed: {exc}")
    st.stop()


# Personality dropdown
PERSONALITIES = list(prompts.PERSONALITY_LABELS.keys())
if "coach_personality" not in st.session_state:
    st.session_state["coach_personality"] = "default"

# Cold-start suggestions for the chat tab. Every one must be answerable from
# the orientation payload alone — a starter that returns "that isn't in the
# summary" is worse than no starter at all.
STARTER_PROMPTS = [
    "How consistent have I been lately?",
    "What are my strongest lifts right now?",
    "How does my streak compare to my best?",
    "Anything stalling I should worry about?",
]

st.title("💬 Coach")
st.caption(
    "Weekly and monthly AI-written reviews — plus **💬 Ask Coach**, a chat "
    "that answers questions about your own training. Everything is backed by "
    "your loaded Hevy data, powered by "
    f"{'Microsoft Foundry' if runtime.is_cloud() else 'Copilot'}."
)

header_l, header_r = st.columns([3, 1])
with header_r:
    personality = st.selectbox(
        "Personality",
        PERSONALITIES,
        index=PERSONALITIES.index(st.session_state["coach_personality"]),
        format_func=lambda k: prompts.PERSONALITY_LABELS[k],
        key="coach_personality_picker",
    )
    if personality != st.session_state["coach_personality"]:
        st.session_state["coach_personality"] = personality

tabs = st.tabs(["📅 Weekly", "🗓️ Monthly", "💬 Ask Coach", "🎭 Settings"])

# =====================================================================
# WEEKLY TAB
# =====================================================================
with tabs[0]:
    ctrl_l, ctrl_r = st.columns([3, 1])
    with ctrl_l:
        default_week = summary.last_complete_week()
        st.markdown(
            f"**Target week:** `{default_week.label}` "
            f"({default_week.week_start} → {default_week.week_end})"
        )
        st.caption(
            "Defaults to the last complete ISO week. The current week becomes "
            "the target on Mondays."
        )
    with ctrl_r:
        gen_weekly = st.button("Generate weekly review", type="primary",
                               use_container_width=True, key="gen_weekly")

    if gen_weekly:
        with st.spinner("Building summary…"):
            week_summary = summary.build_weekly(df, default_week)
        with st.spinner("Asking the coach…"):
            prompt = prompts.weekly_review_prompt(
                week_summary, personality=st.session_state["coach_personality"]
            )
            body = call_coach(
                [Message(role="system", content=prompt)],
                CallKind.REVIEW,
                180.0,
            )
        md = render.weekly_review_md(
            week_summary, body,
            personality=st.session_state["coach_personality"],
        )
        st.session_state["coach_weekly_md"] = md
        st.session_state["coach_weekly_label"] = default_week.label

    # Render the most recent review (if any) so it survives reruns
    md = st.session_state.get("coach_weekly_md")
    label = st.session_state.get("coach_weekly_label")
    if md:
        # Strip frontmatter for display — it's only useful in the saved file
        display_md = md
        if display_md.startswith("---"):
            end = display_md.find("\n---", 3)
            if end != -1:
                display_md = display_md[end + 4 :].lstrip()
        st.markdown('<div class="it-review-card">', unsafe_allow_html=True)
        st.markdown(display_md, unsafe_allow_html=False)
        st.markdown("</div>", unsafe_allow_html=True)

        ui.section_title("Export")
        if runtime.is_cloud():
            ec2, ec3, ec4 = st.columns(3)
        else:
            ec1, ec2, ec3, ec4 = st.columns([2, 1, 1, 1])
            with ec1:
                vault_path = st.text_input(
                    "Vault path",
                    value="vault-output",
                    key="coach_vault_path",
                    help="Saves to <vault>/Hevy/Reviews/YYYY-Www.md",
                )
                if st.button(
                    "💾 Save to Vault",
                    use_container_width=True,
                    key="save_weekly_vault",
                ):
                    try:
                        out = save_weekly_review(md, Path(vault_path), label)
                        st.success(f"✓ Saved → `{out}`")
                    except OSError as exc:
                        st.error(f"Save failed: {exc}")
        with ec2:
            st.download_button(
                "⬇️ .md",
                data=md.encode("utf-8"),
                file_name=f"{label}.md",
                mime="text/markdown",
                use_container_width=True,
                key="dl_weekly_md",
            )
        with ec3:
            _render_pdf_export(
                md, label=label, title=f"Weekly Review · {label}", slot="weekly"
            )
        with ec4:
            with st.popover("📋 Copy"):
                st.code(md, language="markdown")
    else:
        st.markdown(
            '<div class="it-coach-empty">Click <b>Generate weekly review</b> '
            'to ask the coach about this week\'s training.<br><br>'
            'Got a specific question instead? Open '
            '<b>💬 Ask Coach</b> above.</div>',
            unsafe_allow_html=True,
        )

# =====================================================================
# MONTHLY TAB
# =====================================================================
with tabs[1]:
    ctrl_l, ctrl_r = st.columns([3, 1])
    with ctrl_l:
        # Default: last complete month
        today = date.today()
        first_of_this = today.replace(day=1)
        last_of_prev = first_of_this - timedelta(days=1)
        default_month = summary.MonthRange.from_end(last_of_prev)
        st.markdown(
            f"**Target month:** `{default_month.label}` "
            f"({default_month.month_start} → {default_month.month_end})"
        )
    with ctrl_r:
        gen_monthly = st.button("Generate monthly recap", type="primary",
                                use_container_width=True, key="gen_monthly")

    if gen_monthly:
        with st.spinner("Building summary…"):
            month_summary = summary.build_monthly(df, default_month)
        with st.spinner("Asking the coach…"):
            prompt = prompts.monthly_review_prompt(
                month_summary, personality=st.session_state["coach_personality"]
            )
            body = call_coach(
                [Message(role="system", content=prompt)],
                CallKind.REVIEW,
                240.0,
            )
        md = render.monthly_review_md(
            month_summary, body,
            personality=st.session_state["coach_personality"],
        )
        st.session_state["coach_monthly_md"] = md
        st.session_state["coach_monthly_label"] = default_month.label

    md = st.session_state.get("coach_monthly_md")
    label = st.session_state.get("coach_monthly_label")
    if md:
        display_md = md
        if display_md.startswith("---"):
            end = display_md.find("\n---", 3)
            if end != -1:
                display_md = display_md[end + 4 :].lstrip()
        st.markdown('<div class="it-review-card">', unsafe_allow_html=True)
        st.markdown(display_md, unsafe_allow_html=False)
        st.markdown("</div>", unsafe_allow_html=True)

        ui.section_title("Export")
        if runtime.is_cloud():
            ec2, ec3, ec4 = st.columns(3)
        else:
            ec1, ec2, ec3, ec4 = st.columns([2, 1, 1, 1])
            with ec1:
                vault_path = st.text_input(
                    "Vault path",
                    value="vault-output",
                    key="coach_monthly_vault_path",
                )
                if st.button(
                    "💾 Save to Vault",
                    use_container_width=True,
                    key="save_monthly_vault",
                ):
                    try:
                        out = save_monthly_review(md, Path(vault_path), label)
                        st.success(f"✓ Saved → `{out}`")
                    except OSError as exc:
                        st.error(f"Save failed: {exc}")
        with ec2:
            st.download_button(
                "⬇️ .md",
                data=md.encode("utf-8"),
                file_name=f"{label}.md",
                mime="text/markdown",
                use_container_width=True,
                key="dl_monthly_md",
            )
        with ec3:
            _render_pdf_export(
                md, label=label, title=f"Monthly Recap · {label}", slot="monthly"
            )
        with ec4:
            with st.popover("📋 Copy"):
                st.code(md, language="markdown")
    else:
        st.markdown(
            '<div class="it-coach-empty">Click <b>Generate monthly recap</b> '
            'for a deeper retrospective with strength trajectories.<br><br>'
            'Got a specific question instead? Open '
            '<b>💬 Ask Coach</b> above.</div>',
            unsafe_allow_html=True,
        )

# =====================================================================
# ASK YOUR DATA TAB
# =====================================================================
with tabs[2]:
    st.caption(
        "Ask about your entire loaded history. Try your highest-volume session, "
        "then ask for its sets. Working sets count by default. Workout titles, "
        "descriptions and exercise notes stay out of chat."
    )

    frame_digest = hashlib.sha256(pd.util.hash_pandas_object(df).values.tobytes()).digest()
    if st.session_state.get("coach_chat_frame") != frame_digest:
        st.session_state["coach_chat_frame"] = frame_digest
        st.session_state["coach_chat_history"] = []

    starter_click: str | None = None
    if st.session_state["coach_chat_history"]:
        _, clear_col = st.columns([3, 1])
        with clear_col:
            if st.button("🧹 Clear chat", use_container_width=True):
                st.session_state["coach_chat_history"] = []
                st.rerun()
    else:
        st.markdown(
            '<div class="it-chat-hint">Not sure what to ask? Tap a starter:</div>',
            unsafe_allow_html=True,
        )
        starter_cols = st.columns(2)
        for index, starter in enumerate(STARTER_PROMPTS):
            with starter_cols[index % 2]:
                if st.button(starter, key=f"coach_starter_{index}", use_container_width=True):
                    starter_click = starter

    # Render history
    for role, content in st.session_state["coach_chat_history"]:
        with st.chat_message(role):
            st.markdown(content)

    # st.chat_input must be called unconditionally. Writing
    # `starter_click or st.chat_input(...)` short-circuits, so clicking a
    # starter skips the widget entirely and the input vanishes for the rest
    # of that run.
    typed_input = st.chat_input("Ask the coach about your training…")
    user_input = starter_click or typed_input
    if user_input:
        st.session_state["coach_chat_history"].append(("user", user_input))
        with st.chat_message("user"):
            st.markdown(user_input)

        with st.chat_message("assistant"):
            with st.spinner("Thinking…"):
                reply = ask_coach(
                    user_input,
                    # exclude the just-added user message
                    st.session_state["coach_chat_history"][:-1],
                    180.0,
                )
            st.markdown(reply)
        st.session_state["coach_chat_history"].append(("assistant", reply))

# =====================================================================
# SETTINGS TAB
# =====================================================================
with tabs[3]:
    st.markdown("### Personality")
    st.caption(
        "Pick the voice the coach should write in. The factual contract is "
        "identical across all five — only the tone shifts."
    )
    for key, label in prompts.PERSONALITY_LABELS.items():
        st.markdown(f"- **{label}** (`{key}`)")

    st.divider()
    st.markdown("### Provider")
    if runtime.is_cloud():
        review_model = models.resolve_profile("review")
        chat_model = models.resolve_profile("chat")
        st.success("Using **Microsoft Foundry** with per-task model routing.")
        st.markdown(
            f"- Reviews: `{review_model.deployment}` "
            f"(€{review_model.input_eur_per_million:.2f} in / "
            f"€{review_model.output_eur_per_million:.2f} out per 1M tokens)\n"
            f"- Chat: `{chat_model.deployment}` "
            f"(€{chat_model.input_eur_per_million:.2f} in / "
            f"€{chat_model.output_eur_per_million:.2f} out per 1M tokens)"
        )
        try:
            limiter = _get_usage_limiter()
            usage = limiter.snapshot(auth.current_user().user_id)
        except UsageRepositoryError:
            st.warning("Usage counters are temporarily unavailable.")
        else:
            st.markdown(
                f"- Reviews today/month: **{usage.review_daily} / {usage.review_monthly}**\n"
                f"- Estimated chat questions remaining today: "
                f"**{usage.chat_questions_remaining(limiter.policy)}** "
                "(subject to the shared budget)\n"
                f"- Estimated global AI spend this month: "
                f"**€{usage.global_monthly_cost_eur:.4f}**"
            )
    else:
        provider_name = os.environ.get("COACH_LLM", "real")
        if provider_name == "mock":
            st.warning(
                "Currently using the **MOCK** provider "
                "(set `COACH_LLM=real` to use Copilot)."
            )
        else:
            st.success("Using the **Copilot SDK** via your Copilot subscription.")
        st.caption(
            "Set `COACH_LLM=mock` before launching Streamlit to develop without "
            "using Copilot. The mock returns a deterministic response."
        )

    st.divider()
    st.markdown("### Data source")
    st.markdown(f"- **Loaded CSV:** `{source_label}`")
    st.markdown(f"- **Bodyweight:** {body_weight:.1f} kg")

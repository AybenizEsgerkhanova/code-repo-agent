
import os
import sys
from pathlib import Path

import streamlit as st

# src qovluğunu Python import path-ə əlavə edirik
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from repo_agent.agent.loop import AgentSession
from repo_agent.agent.render import render_event, render_result
from repo_agent.config import DEFAULT_SAMPLE_REPO, Settings
from repo_agent.llm.factory import MODEL_PRESETS, build_llm
from repo_agent.prompts import DEFAULT_VERSION, available_versions


st.set_page_config(
    page_title="Code Repository Agent",
    page_icon="🛠️",
    layout="wide"
)


def load_secrets():
    """Streamlit secrets məlumatlarını environment variables-a ötürür."""
    keys = [
        "ANTHROPIC_API_KEY",
        "GROQ_API_KEY",
        "OPENAI_COMPAT_API_KEY",
        "OPENAI_COMPAT_BASE_URL",
        "AGENT_TOOL_BACKEND",
    ]

    for key in keys:
        try:
            value = st.secrets.get(key)
            if value:
                os.environ[key] = str(value)
        except Exception:
            pass


def init_state():
    defaults = {
        "session": None,
        "generator": None,
        "logs": [],
        "pending_diff": None,
        "result": None,
        "error": None,
    }

    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def advance_agent(decision=None):
    """Agent generator-unu davam etdirir və hadisələri göstərmək üçün saxlayır."""

    gen = st.session_state.generator

    if gen is None:
        return

    try:
        while True:
            event = gen.send(decision)
            decision = None

            line = render_event(event)

            if line:
                st.session_state.logs.append(line)

            if event.type == "approval_request":
                request = event.data["request"]
                st.session_state.pending_diff = request.diff
                return

    except StopIteration as stop:
        result = stop.value

        st.session_state.generator = None
        st.session_state.pending_diff = None

        output = render_result(result)

        if result.report.get("pr_description"):
            output += (
                "\n\n---\n"
                "#### Pull request description\n"
                + result.report["pr_description"]
            )

        st.session_state.result = output


def start_agent(task, model, student_mode, prompt_version):
    task = task.strip()

    if not task:
        st.warning("Tapşırığı daxil et.")
        return

    load_secrets()

    try:
        settings = Settings.from_env()
        llm = build_llm(model, settings)

        if st.session_state.session:
            st.session_state.session.close()

        session = AgentSession(
            llm,
            DEFAULT_SAMPLE_REPO,
            settings,
            prompt_version=prompt_version,
            student_mode=student_mode
        )

        st.session_state.session = session
        st.session_state.generator = session.ask_iter(task)
        st.session_state.logs = []
        st.session_state.pending_diff = None
        st.session_state.result = None
        st.session_state.error = None

        advance_agent()

    except Exception as exc:
        st.session_state.error = str(exc)


def reset_session():
    session = st.session_state.session

    if session:
        session.close()

    st.session_state.session = None
    st.session_state.generator = None
    st.session_state.logs = []
    st.session_state.pending_diff = None
    st.session_state.result = None
    st.session_state.error = None


# ---------------- UI ----------------

init_state()

st.title("🛠️ Code Repository Agent")

st.write(
    "Repository-ni analiz et, testləri işə sal, "
    "xətaları tap və patch-i təsdiqlə."
)

with st.sidebar:
    st.header("Settings")

    model = st.selectbox(
        "Model",
        options=list(MODEL_PRESETS.keys()),
        index=list(MODEL_PRESETS.keys()).index("sonnet")
    )

    prompt_version = st.selectbox(
        "Prompt version",
        options=available_versions(),
        index=available_versions().index(DEFAULT_VERSION)
    )

    student_mode = st.checkbox(
        "Student mode (hints first)",
        value=False
    )

    st.divider()

    st.caption(f"Repository: {DEFAULT_SAMPLE_REPO.name}")

task = st.text_area(
    "Task",
    placeholder="The binary search tests fail. Find the cause and fix it.",
    height=120
)

if st.button("🚀 Send task", type="primary"):
    start_agent(task, model, student_mode, prompt_version)

if st.session_state.error:
    st.error(st.session_state.error)

# Agent addımları
left, right = st.columns([3, 4])

with left:
    st.subheader("Agent steps")

    if st.session_state.logs:
        st.markdown("\n\n".join(st.session_state.logs))
    else:
        st.caption("Hələ heç bir addım yoxdur.")

with right:
    st.subheader("Result")

    if st.session_state.pending_diff is not None:
        st.warning("Agent patch hazırlayıb. Təsdiqini gözləyir.")

        st.code(
            st.session_state.pending_diff,
            language="diff"
        )

        col1, col2 = st.columns(2)

        with col1:
            if st.button("✅ Approve patch"):
                st.session_state.pending_diff = None
                advance_agent(True)
                st.rerun()

        with col2:
            if st.button("❌ Reject patch"):
                st.session_state.pending_diff = None
                advance_agent(False)
                st.rerun()

    if st.session_state.result:
        st.markdown(st.session_state.result)

if st.button("🔄 New session"):
    reset_session()
    st.rerun()

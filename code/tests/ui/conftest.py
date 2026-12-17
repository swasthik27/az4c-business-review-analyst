"""Runs the real page and the real backend. Only the model service is replaced, by scripted replies."""
from __future__ import annotations

import threading
import time
from importlib.util import find_spec

import pytest
from pydantic import SecretStr

import app.config
import dashboard.jobs
from app.config import CODE_DIR, ProviderSettings, load_settings
from app.runner import run_case
from tests.integration.conftest import Script

if find_spec("streamlit"):
    import streamlit as st
    from streamlit.testing.v1 import AppTest
else:
    collect_ignore_glob = ["test_*.py"]  # the dashboard is optional: see requirements-ui.txt

PAGE = str(CODE_DIR / "streamlit_app.py")
SECRET = "not-a-real-key-but-must-stay-hidden-4711"


@pytest.fixture
def ui_settings(tmp_path):
    key = ProviderSettings(api_key=SecretStr(SECRET), base_url="http://127.0.0.1:9")
    none = ProviderSettings(api_key=SecretStr(""), base_url="")
    return load_settings({}).model_copy(update={
        "gemini": key, "groq": none, "mock_system_dir": tmp_path / "mock_system", "trace_dir": tmp_path / "traces",
        "quota_file": tmp_path / "quota.json"})


@pytest.fixture
def backend(monkeypatch, tmp_path, ui_settings):
    """Scripted replies for the page's runs. `backend.cases` lists every run that really started."""
    class Backend:
        def __init__(self):
            self.replies, self.cases, self.settings = {}, [], ui_settings
            self.gate = threading.Event()
            self.gate.set()

        def run(self, case, settings):
            self.cases.append(case)
            assert self.gate.wait(30)
            replies = {name: list(items) for name, items in self.replies.items()}
            return run_case(case, settings=settings, transports={"gemini": Script(replies)}, sleep=lambda s: None)

    made, original = Backend(), dashboard.jobs.AnalysisRunner
    monkeypatch.setattr(dashboard.jobs, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(dashboard.jobs, "AnalysisRunner", lambda: original(made.run, tmp_path / "results"))
    monkeypatch.setattr(app.config, "load_settings", lambda: made.settings)
    st.cache_resource.clear()
    st.cache_data.clear()
    yield made
    made.gate.set()
    st.cache_resource.clear()
    st.cache_data.clear()


@pytest.fixture
def page(backend):
    """Opens the page as a new browser session."""
    return lambda: AppTest.from_file(PAGE, default_timeout=60).run()


def finish(at: AppTest, seconds: float = 60) -> AppTest:
    """Wait for the run in progress and show its result, as the page's timer does."""
    end = time.monotonic() + seconds
    while not at.session_state["job"].done:
        assert time.monotonic() < end
        time.sleep(0.05)
    return at.run()


def ask(at: AppTest, question: str) -> AppTest:
    at.text_area(key="question").set_value(question)
    return at.button(key="run").click().run()


def everything(at: AppTest) -> str:
    """All text and data that the page sends to the browser."""
    return "\n".join(str(element.proto) for element in at.main) + "\n".join(str(e.proto) for e in at.sidebar)

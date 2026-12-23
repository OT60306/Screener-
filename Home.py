import sys
import threading
from pathlib import Path

import streamlit as st

_SRC = Path(__file__).resolve().parent / "src"


@st.cache_resource
def _src_version() -> dict:
    """Process-wide: the newest src/ file time this server has loaded."""
    return {"stamp": None, "lock": threading.Lock()}


def _reload_src_if_changed() -> None:
    """A deploy pulls new code into the running server, which reruns the pages
    but keeps the src.* modules it already imported, so a page importing a new
    name failed with ImportError until the app was rebooted. When any src/ file
    is newer than what was loaded, drop src.* so this run imports it fresh."""
    stamp = max((f.stat().st_mtime_ns for f in _SRC.rglob("*.py")), default=0)
    version = _src_version()
    with version["lock"]:
        if version["stamp"] is not None and stamp != version["stamp"]:
            for name in [m for m in list(sys.modules) if m == "src" or m.startswith("src.")]:
                sys.modules.pop(name, None)
        version["stamp"] = stamp


_reload_src_if_changed()

from src.common.theme import apply_theme  # noqa: E402 — after the reload check

st.set_page_config(page_title="Stock Intel & Health Scorecard", layout="wide")
apply_theme()

# st.navigation controls the sidebar explicitly — only the pages listed below
# appear (no separate "Home" entry auto-generated from this entry script).
# The app opens directly on Market Pulse.
pages = [
    st.Page("pages/1_Market_Pulse.py", title="Market Pulse", default=True),
    st.Page("pages/3_Health_Scorecard.py", title="Sector Screening"),
    st.Page("pages/2_Trading_Scanner.py", title="Trading Scanner"),
    st.Page("pages/4_The_Failure.py", title="The Failure"),
]
st.navigation(pages).run()

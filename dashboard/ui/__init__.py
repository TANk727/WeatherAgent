"""The dashboard's one frontend component (Streamlit Custom Components v2).

`web/` holds the source; the JavaScript files are joined, in this order, into a
single ES module, so no build step is needed.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st

WEB = Path(__file__).resolve().parent / "web"
SCRIPTS = ("kit", "scene", "forecast", "models", "agents", "climate", "main")


def assets() -> tuple[str, str]:
    """(css, js)."""
    js = "\n".join((WEB / f"{name}.js").read_text(encoding="utf-8") for name in SCRIPTS)
    return (WEB / "style.css").read_text(encoding="utf-8"), js


def mount(payload: dict, page: str, on_retry) -> None:
    css, js = assets()
    component = st.components.v2.component("weatheragent", html='<div class="wa"></div>',
                                           css=css, js=js)
    component(data={"payload": payload, "page": page}, key="weatheragent",
              on_retry_change=on_retry)

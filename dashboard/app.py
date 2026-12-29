"""WeatherAgent dashboard. Read only.

    python -m pip install -r dashboard/requirements.txt
    streamlit run dashboard/app.py

It reads the public snapshot the hourly workflow publishes, so it needs no key.
To read Hopsworks directly instead (full requirements and `.env`), set
`DASHBOARD_SOURCE=hopsworks`. It never writes and never calls a provider.

One component draws all four pages (`ui/`). Moving between pages happens in the
browser; the Streamlit pages below only make each page's own address work.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from dashboard import ui  # noqa: E402
from dashboard.ui import payload  # noqa: E402
from src.dashboard import data  # noqa: E402

REFRESH_SECONDS = 300


@st.cache_resource
def _kept() -> dict:
    return {}  # the last snapshot this server read


@st.cache_data(ttl=REFRESH_SECONDS, show_spinner="Reading the latest data")
def _load() -> dict:
    return data.load()


def _optional(name: str) -> dict | None:
    try:
        return data.read_json(name)
    except (OSError, ValueError):
        return None


@st.fragment(run_every=REFRESH_SECONDS)
def show(page: str) -> None:
    kept, failed = _kept(), False
    try:
        kept["found"] = _load()
    except Exception:  # details could name paths or hosts
        failed = True
    made = payload.build(kept.get("found"), pd.Timestamp.now(tz="UTC"), load_failed=failed,
                         explanations=_optional("explanations.json"),
                         climate=_optional("climate.json"))
    ui.mount(made, page, on_retry=_load.clear)


def forecast() -> None:
    show("forecast")


def activity() -> None:
    show("agents")


def models() -> None:
    show("models")


def climate() -> None:
    show("climate")


st.set_page_config("WeatherAgent: Karachi forecast intelligence",
                   str(Path(__file__).parent / "static" / "favicon.svg"), layout="wide")
# "/" is the default page. A default page has no address of its own, so the
# same page is registered again as /forecast for direct links.
st.navigation([
    st.Page(forecast, title="WeatherAgent", url_path="home", default=True),
    st.Page(forecast, title="Forecast", url_path="forecast"),
    st.Page(activity, title="Agents", url_path="activity"),
    st.Page(activity, title="Agent Operations", url_path="agents"),
    st.Page(models, title="Models", url_path="models"),
    st.Page(climate, title="Climate", url_path="climate"),
], position="hidden").run()

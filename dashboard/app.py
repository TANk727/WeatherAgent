"""AgentWeather dashboard. Read only.

    python -m streamlit run dashboard/app.py
"""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dashboard import views  # noqa: E402

st.set_page_config("AgentWeather Karachi", ":material/partly_cloudy_day:", layout="wide")
page = st.navigation([
    st.Page(views.forecast, title="Forecast", url_path="forecast", default=True),
    st.Page(views.activity, title="Agent activity", url_path="activity"),
    st.Page(views.models, title="Models and drift", url_path="models"),
    st.Page(views.climate, title="Karachi's climate", url_path="climate"),
], position="top")
page.run()
st.caption("Weather inputs from GFS and air quality from CAMS, through Open-Meteo.com "
           "(CC BY 4.0); contains Copernicus Atmosphere Monitoring Service information. "
           "All times are Pakistan time (PKT).")

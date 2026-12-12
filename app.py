"""Kirbancials entrypoint.

The password gate runs before every page. Profit & Loss is the landing page,
the overview. Alerts is the next sidebar page. Balance Sheet follows Alerts.
Vehicles follows Balance Sheet. Bills follows Vehicles. CF Planning follows
Bills. CF Analysis follows CF Planning. Recurring follows CF Analysis.
VWH P&L follows Recurring. JD follows VWH P&L.
"""

from __future__ import annotations

import streamlit as st

from kirbancials.alerts import alerts_nav_label, open_alert_count
from kirbancials.auth import log_out, remember_me_available, render_cookie_sync, require_login
from kirbancials.refresh import refresh_data, refreshed_caption

st.set_page_config(page_title="Kirbancials", layout="wide")
require_login()

navigation = st.navigation(
    [
        st.Page("views/profit_and_loss.py", title="Profit & Loss", default=True),
        st.Page("views/alerts.py", title="Alerts", url_path="alerts"),
        st.Page("views/balance_sheet.py", title="Balance Sheet", url_path="balance-sheet"),
        st.Page("views/vehicles.py", title="Vehicles", url_path="vehicles"),
        st.Page("views/bills.py", title="Bills", url_path="bills"),
        st.Page("views/cf_planning.py", title="CF Planning", url_path="cf-planning"),
        st.Page("views/cf2.py", title="CF Analysis", url_path="cf2"),
        st.Page("views/recurring.py", title="Recurring", url_path="recurring"),
        st.Page("views/vwh_pl.py", title="VWH P&L", url_path="vwh"),
        st.Page("views/jd.py", title="JD", url_path="jd"),
        st.Page("views/source_detail.py", title="Source detail", url_path="source"),
        st.Page("views/daily.py", title="Daily spending", url_path="daily"),
        st.Page("views/statements.py", title="Monthly statements", url_path="statements"),
    ],
    position="hidden",
)

_, refresh_col = st.columns([8, 1])
with refresh_col:
    if st.button("Refresh", key="refresh_header"):
        refresh_data()

with st.sidebar:
    if st.button("Refresh data", key="refresh_sidebar"):
        refresh_data()
    st.caption(refreshed_caption())
    st.page_link("views/profit_and_loss.py", label="Profit & Loss")
    st.page_link("views/alerts.py", label=alerts_nav_label(open_alert_count()))
    st.page_link("views/balance_sheet.py", label="Balance Sheet")
    st.page_link("views/vehicles.py", label="Vehicles")
    st.page_link("views/bills.py", label="Bills")
    st.page_link("views/cf_planning.py", label="CF Planning")
    st.page_link("views/cf2.py", label="CF Analysis")
    st.page_link("views/recurring.py", label="Recurring")
    st.page_link("views/vwh_pl.py", label="VWH P&L")
    st.page_link("views/jd.py", label="JD")
    st.page_link("views/daily.py", label="Daily spending")
    st.page_link("views/statements.py", label="Monthly statements")
    if not remember_me_available():
        st.caption("Remembered login is off until AUTH_COOKIE_SECRET is set.")
    if st.button("Log out", key="log_out"):
        log_out()
    render_cookie_sync()

navigation.run()

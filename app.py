"""TFSA Portfolio Tracker - Streamlit entry point.  Run:  streamlit run app.py"""

import streamlit as st

from tfsa import db
from views.common import inject_css, refresh_prices, seed_demo

st.set_page_config(page_title="TFSA Tracker", page_icon=":material/savings:", layout="wide")
inject_css()
DEMO = db.demo_mode()
if DEMO:
    seed_demo()

pages = st.navigation([
    st.Page("views/overview.py", title="Overview", icon=":material/space_dashboard:", default=True),
    st.Page("views/performance.py", title="Performance", icon=":material/monitoring:"),
    st.Page("views/holdings.py", title="Holdings", icon=":material/pie_chart:"),
    st.Page("views/income.py", title="Income", icon=":material/payments:"),
    st.Page("views/planner.py", title="Planner", icon=":material/target:"),
    st.Page("views/transactions.py", title="Transactions", icon=":material/receipt_long:"),
    st.Page("views/room.py", title="Contribution room", icon=":material/account_balance:"),
    st.Page("views/ideas.py", title="Idea log", icon=":material/lightbulb:"),
    st.Page("views/settings.py", title="Settings", icon=":material/settings:"),
])

with st.sidebar:
    st.markdown('<div class="sidebar-brand">TFSA Tracker</div>', unsafe_allow_html=True)
    st.caption("Wealthsimple · CAD · local SQLite")
    if DEMO:
        st.markdown('<span class="badge stale">Demo mode · sample data</span>', unsafe_allow_html=True)
    if st.button("Refresh prices", icon=":material/refresh:", width="stretch"):
        refresh_prices()
        st.cache_data.clear()
        st.rerun()

pages.run()

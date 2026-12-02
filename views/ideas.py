import math

import streamlit as st

from tfsa import db, market
from views.common import _quotes, data_changed, money, page_header, pct

page_header("Idea log", "Investment theses with entry, target and stop — checked against live prices.")

STATUSES = ["Watching", "Open", "Closed"]
ideas = db.load_ideas()

# live prices for every idea symbol (reuses the ticker resolver + quote cache)
tick = {}
for sym in ideas["symbol"].unique() if not ideas.empty else []:
    tick[sym], _ = market.resolve_symbol(sym)
quotes, _, _ = _quotes(tuple(sorted(set(tick.values()))), st.session_state.get("price_nonce", 0)) if tick else ({}, True, "")


def idea_form(key: str, idea=None):
    g = (lambda k, d=None: (idea.get(k) if idea is not None and idea.get(k) is not None and not
                            (isinstance(idea.get(k), float) and math.isnan(idea.get(k))) else d))
    with st.form(key, clear_on_submit=idea is None):
        c = st.columns([1, 2, 1, 1])
        sym = c[0].text_input("Symbol", value=g("symbol", ""), placeholder="XEQT, SHOP…")
        title = c[1].text_input("Title", value=g("title", ""), placeholder="One-line pitch")
        status = c[2].selectbox("Status", STATUSES, index=STATUSES.index(g("status", "Watching")))
        conv = c[3].slider("Conviction", 1, 5, int(g("conviction", 3)))
        thesis = st.text_area("Thesis", value=g("thesis", ""), height=110,
                              placeholder="Why it's mispriced, catalysts, what would prove you wrong…")
        c = st.columns(4)
        entry = c[0].number_input("Entry price", min_value=0.0, value=float(g("entry_price", 0.0)), format="%.2f")
        target = c[1].number_input("Target price", min_value=0.0, value=float(g("target_price", 0.0)), format="%.2f")
        stop = c[2].number_input("Stop loss", min_value=0.0, value=float(g("stop_loss", 0.0)), format="%.2f")
        tags = c[3].text_input("Tags", value=g("tags", ""), placeholder="growth, dividend, CAD…")
        submitted = st.form_submit_button("Save idea" if idea is None else "Update", type="primary")
    if submitted:
        if not sym.strip():
            st.error("Symbol is required.")
            return
        if target and stop and entry and not (stop < entry < target):
            st.warning("For a long idea, stop < entry < target is expected — saved anyway.")
        db.save_idea(dict(symbol=sym, title=title, thesis=thesis, entry_price=entry or None,
                          target_price=target or None, stop_loss=stop or None, conviction=conv,
                          status=status, tags=tags), None if idea is None else int(idea["id"]))
        data_changed()
        st.rerun()


with st.expander("New idea", icon=":material/add:", expanded=ideas.empty):
    idea_form("new_idea")

if ideas.empty:
    st.stop()

flt = st.segmented_control("Filter", ["All"] + STATUSES, default="All", label_visibility="collapsed")
view = ideas if flt in (None, "All") else ideas[ideas["status"] == flt]


def num(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else float(x)


cols = st.columns(2, gap="medium")
for i, (_, idea) in enumerate(view.iterrows()):
    sym = idea["symbol"]
    q = quotes.get(tick.get(sym, ""), {})
    price = q.get("price")
    ccy = q.get("currency") or ""
    entry, target, stop = num(idea["entry_price"]), num(idea["target_price"]), num(idea["stop_loss"])
    alert = ""
    if price and target and price >= target:
        alert = '<span class="pill alert">target hit</span>'
    elif price and stop and price <= stop:
        alert = '<span class="pill alert">stop hit</span>'
    up = (target / price - 1) if (price and target) else None
    down = (stop / price - 1) if (price and stop) else None
    rr = ((target - price) / (price - stop)) if (price and target and stop and price > stop) else None
    since = (price / entry - 1) if (price and entry) else None

    meter = ""
    if price and target and stop and target > stop:
        lo, hi = min(stop, price), max(target, price)
        span = hi - lo or 1
        pos = (price - lo) / span * 100
        s_pos, t_pos = (stop - lo) / span * 100, (target - lo) / span * 100
        meter = (f'<div class="meter"><div class="fill" style="left:{s_pos:.1f}%;width:{max(pos - s_pos, 0):.1f}%;'
                 f'background:linear-gradient(90deg,#f87171,#fbbf24)"></div>'
                 f'<div class="fill" style="left:{pos:.1f}%;width:{max(t_pos - pos, 0):.1f}%;background:rgba(34,197,94,.35)"></div>'
                 f'<div class="tick" style="left:calc({pos:.1f}% - 1px)"></div></div>'
                 f'<div class="meter-labels"><span>stop {stop:,.2f}</span><span>now {price:,.2f}</span>'
                 f'<span>target {target:,.2f}</span></div>')

    footer = " · ".join(x for x in (f"Since entry {entry:,.2f}: {pct(since)}" if since is not None else "",
                                     idea["tags"] or "") if x)
    stars = "★" * int(idea["conviction"] or 0) + "☆" * (5 - int(idea["conviction"] or 0))
    status = idea["status"] or "Watching"
    html = f"""
<div class="card">
  <div class="idea-head">
    <div><span class="idea-sym">{sym}</span><span class="pill {status.lower()}">{status}</span>{alert}</div>
    <div class="subtle">{stars}</div>
  </div>
  <div style="margin:.25rem 0 .5rem;font-weight:600">{idea['title'] or ''}</div>
  <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:.5rem;font-variant-numeric:tabular-nums">
    <div><div class="subtle">Price</div><b>{f'{price:,.2f} {ccy}' if price else '—'}</b></div>
    <div><div class="subtle">To target</div><b style="color:#22c55e">{pct(up) if up is not None else '—'}</b></div>
    <div><div class="subtle">To stop</div><b style="color:#f87171">{pct(down) if down is not None else '—'}</b></div>
    <div><div class="subtle">Reward : risk</div><b>{f'{rr:.1f} : 1' if rr else '—'}</b></div>
  </div>
  {meter}
  <div class="subtle" style="margin-top:.5rem">{footer}</div>
</div>"""
    with cols[i % 2]:
        st.markdown(html, unsafe_allow_html=True)
        with st.expander("Thesis & edit"):
            st.markdown(idea["thesis"] or "_No thesis written._")
            idea_form(f"edit_{idea['id']}", idea.to_dict())
            if st.button("Delete idea", key=f"del_{idea['id']}", icon=":material/delete:"):
                db.delete_idea(int(idea["id"]))
                data_changed()
                st.rerun()

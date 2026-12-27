"""Statikyu dashboard: pooled team sheet analytics for one regulation.

Presentation only. Every number shown here comes from the same shared
functions the CLI uses (usage.pooled_usage_for_events,
usage.teammates_from_store, regulations.latest_regulation, analytics,
storage), so the dashboard matches the CLI for the same selection.
SQLite stays the single source of truth: the sidebar's import button
runs usage.select_events (network fetch, idempotent ingest), and every
view reads back from the store.

Run with:
    python -m pip install streamlit
    streamlit run app.py
"""

from urllib.error import URLError

import streamlit as st

from regulations import latest_regulation
from storage import (
    DEFAULT_DB_PATH,
    get_event_info,
    init_db,
    list_event_ids,
    list_regulations,
)
from usage import (
    TOURNAMENT_URL_ROOT,
    fetch_recent_vgc_events,
    pooled_usage_for_events,
    select_events,
    teammates_from_store,
)

st.set_page_config(page_title="Statikyu", page_icon="📊", layout="wide")


@st.cache_data(show_spinner=False)
def _load_pool(db_path, selected, top_cut):
    """Cached store read: pooled usage for one event selection."""
    conn = init_db(db_path)
    try:
        return pooled_usage_for_events(conn, selected, top_cut)
    finally:
        conn.close()


@st.cache_data(show_spinner=False)
def _load_teammates(db_path, selected, target_id, top_cut):
    """Cached store read: teammate ranking for one event selection."""
    conn = init_db(db_path)
    try:
        return teammates_from_store(conn, selected, target_id, top_cut)
    finally:
        conn.close()


@st.cache_data(show_spinner=False, ttl=300)
def _load_shared_state(db_path):
    """Cached store read: detection, stored regulations, and event metadata.

    latest_regulation can hit the network (the Bulbapedia schedule, the
    Limitless listing), so it must not run on every Streamlit rerun —
    every sidebar interaction reruns the script. The 5-minute TTL bounds
    how stale a detection can get; the import button clears the cache
    and reruns, so a fresh import is always reflected immediately.
    """
    conn = init_db(db_path)
    try:
        detection = latest_regulation(fetch_recent_vgc_events, conn=conn)
        regulations = list_regulations(conn)
        stored_events = {
            event_id: get_event_info(conn, event_id)
            for event_id in list_event_ids(conn)
        }
        return detection, regulations, stored_events
    finally:
        conn.close()


def _event_label(info):
    """Format a stored event's metadata as a selector label."""
    name = info["name"] or info["event_id"]
    date = (info["date"] or "")[:10]
    return f"{name} ({date})" if date else name


# ------------------------------------------------------------ shared state
detection, regulations, stored_events = _load_shared_state(DEFAULT_DB_PATH)

# --------------------------------------------------------------- filters
st.sidebar.header("Filters")

options = sorted(set(regulations) | {detection["regulation"]})
regulation = st.sidebar.selectbox(
    "Regulation",
    options,
    index=options.index(detection["regulation"]),
    help=f"Auto-detected latest: {detection['evidence']}",
)

regulation_event_ids = [
    event_id
    for event_id, info in stored_events.items()
    if info["regulation"] == regulation
]
selected_ids = st.sidebar.multiselect(
    "Events",
    regulation_event_ids,
    format_func=lambda event_id: _event_label(stored_events[event_id]),
    default=regulation_event_ids,
)

top_cut_label = st.sidebar.radio("Top cut", ["All", "Top 8"], horizontal=True)
top_cut = 8 if top_cut_label == "Top 8" else None

if st.sidebar.button("Import / Refresh events", use_container_width=True):
    # The dashboard's only write path: the same select_events the CLI
    # runs, scoped to the chosen regulation. Idempotent, so refreshing
    # never inflates counts.
    with st.spinner(f"Importing {regulation} events from Limitless..."):
        try:
            summary = select_events(regulation=regulation, db_path=DEFAULT_DB_PATH)
        except (URLError, OSError, ValueError) as error:
            st.sidebar.error(f"Import failed: {error}")
        else:
            st.cache_data.clear()
            st.sidebar.success(
                f"Imported {summary['event_count']} events with "
                f"{summary['usable_sheets']} usable sheets."
            )
            st.rerun()

# ------------------------------------------------------------------- views
st.title("Statikyu")
st.caption(
    f"Source: published Limitless Play team sheets ({TOURNAMENT_URL_ROOT}), "
    f"pooled across {regulation} events. "
    f"Latest regulation: {detection['regulation']} ({detection['evidence']})."
)

if not selected_ids:
    st.info(
        "No stored events for this selection. Pick events above, or use "
        "Import / Refresh events to build the store."
    )
    st.stop()

eligible, sheets, rows = _load_pool(DEFAULT_DB_PATH, selected_ids, top_cut)

columns = st.columns(3)
columns[0].metric("Events", len(selected_ids))
columns[1].metric("Eligible entries", eligible)
columns[2].metric("Usable sheets", sheets)

if not rows:
    st.warning("No usage to report. Try All instead of Top 8, or import more events.")
    st.stop()

st.subheader("Species usage")
st.bar_chart(rows[:15], x="pokemon", y="usage_pct")

# Sortable table: rows arrive ranked by usage; the selector re-orders.
sort_by = st.selectbox("Sort table by", ["Usage", "Teams", "Name"])
sort_key = {"Usage": "usage_pct", "Teams": "teams_with_pokemon", "Name": "pokemon"}[
    sort_by
]
st.dataframe(
    sorted(rows, key=lambda row: row[sort_key], reverse=sort_by != "Name"),
    use_container_width=True,
)

st.subheader("Teammates")
names_by_id = {row["pokemon_id"]: row["pokemon"] for row in rows}
target_id = st.selectbox(
    "Pokémon",
    list(names_by_id),
    format_func=lambda pokemon_id: names_by_id[pokemon_id],
)
teams_with_target, teammate_rows = _load_teammates(
    DEFAULT_DB_PATH, selected_ids, target_id, top_cut
)
st.caption(
    f"{teams_with_target} usable sheets in this selection contain "
    f"{names_by_id[target_id]}."
)
if teammate_rows:
    st.dataframe(teammate_rows, use_container_width=True)
else:
    st.info("No teammates to report for this Pokémon in the selected events.")

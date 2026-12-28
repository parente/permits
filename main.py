"""Dashboard for Durham, NC building permits.

Loads yearly Parquet partitions from Tigris when configured (falling back to
Durham's public ArcGIS MapServer otherwise) and supports URL-shareable filters,
address-radius search, and synchronized table/map inspection.

See https://live-durhamnc.opendata.arcgis.com/datasets/DurhamNC::all-building-permits/about for
data source details.
"""

import logging
import math
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pydeck as pdk
import requests
import streamlit as st

from data import fetch_arcgis_permits, load_year_from_tigris

logger = logging.getLogger(__name__)


@st.cache_data(ttl=3600, refresh_mode="background")
def load_year(year: int) -> pd.DataFrame:
    """Loads a calendar year of permits from Tigris, falling back to ArcGIS."""
    df = load_year_from_tigris(year)
    if df is not None:
        return df
    logger.info("Falling back to ArcGIS for %d", year)
    df = fetch_arcgis_permits(date(year, 1, 1), date(year, 12, 31))
    logger.info("Fetched %d rows for %d from ArcGIS", len(df), year)
    return df


def query(date_range: tuple[date, date]) -> pd.DataFrame:
    """Loads and slices yearly permit partitions to the requested date range."""
    start_date, end_date = date_range
    frames = [load_year(year) for year in range(start_date.year, end_date.year + 1)]
    non_empty = [frame for frame in frames if len(frame)]
    if not non_empty:
        return pd.DataFrame()
    df = pd.concat(non_empty, ignore_index=True)
    start_ts = pd.Timestamp(start_date)
    end_ts = pd.Timestamp(end_date) + pd.Timedelta(days=1)
    return df[df.ISSUE_DATE.between(start_ts, end_ts, inclusive="left")].sort_values(
        "ISSUE_DATE", ascending=False
    )


@st.cache_data(ttl=86400)
def geocode_address(address: str) -> tuple[float, float] | None:
    """Geocodes a Durham, NC street address using the US Census Geocoder."""
    query_addr = address if "durham" in address.lower() else f"{address}, Durham, NC"
    resp = requests.get(
        "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress",
        params={
            "address": query_addr,
            "benchmark": "Public_AR_Current",
            "format": "json",
        },
        timeout=10,
    )
    resp.raise_for_status()
    matches = resp.json().get("result", {}).get("addressMatches", [])
    if not matches:
        logger.info("Geocode found no match for %r", query_addr)
        return None
    coords = matches[0]["coordinates"]
    lat, lon = float(coords["y"]), float(coords["x"])
    logger.info("Geocoded %r -> (%.5f, %.5f)", query_addr, lat, lon)
    return lat, lon


def haversine_miles(
    lat1: float, lon1: float, lat2: pd.Series, lon2: pd.Series
) -> pd.Series:
    """Returns the great-circle distance in miles from (lat1, lon1) to each (lat2, lon2)."""
    r = 3958.8
    dlat = np.radians(lat2 - lat1)
    dlon = np.radians(lon2 - lon1)
    a = (
        np.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * np.cos(np.radians(lat2))
        * np.sin(dlon / 2) ** 2
    )
    return 2 * r * np.arcsin(np.sqrt(a))


def on_view_click() -> None:
    """Updates the selected dataframe row in state when a row's view button is clicked."""
    if "df" not in st.session_state:
        return
    click = st.session_state.view_click
    selected = st.session_state.df.iloc[[click["row"]]]
    st.session_state.selected_df = selected
    st.query_params["permit"] = str(selected.OBJECTID.iloc[0])


def on_map_select() -> None:
    """Updates the selected dataframe row in state when a map point is selected."""
    if "df" not in st.session_state:
        return
    df = st.session_state.df
    map_state = st.session_state[f"map_{st.session_state.get('map_idx', 0)}"]
    if "scatterplot" in map_state.selection.indices:
        selected = df.iloc[map_state.selection.indices["scatterplot"]]
        st.session_state.selected_df = selected
        st.query_params["permit"] = str(selected.OBJECTID.iloc[0])


def on_filter_change() -> None:
    """Clears cached filtered data when any filter changes."""
    if "df" in st.session_state:
        del st.session_state.df


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    st.set_page_config(page_title="Durham, NC Permits", layout="wide")
    st.title("Durham, NC Permits")

    a, b, c, d = st.columns(4)

    # Filter the ArcGIS query by a date range
    utcnow = datetime.now(UTC)
    date_range = a.date_input(
        label="Date issued",
        key="date_range",
        bind="query-params",
        min_value=datetime(2007, 1, 1),
        value=(utcnow.date() - timedelta(days=90), utcnow.date()),
        on_change=on_filter_change,
        help="Defaults to the last 90 days",
    )

    # Use today's date for the upper bound if one is not selected
    if len(date_range) == 2:
        start_date, end_date = date_range
    elif len(date_range) == 1:
        start_date, end_date = date_range[0], utcnow.date()
    else:
        start_date, end_date = utcnow.date() - timedelta(days=90), utcnow.date()

    df = query((start_date, end_date))

    # Show the number of matching permits
    st.caption(f"{len(df)} matching permits")
    if not len(df):
        return

    # Show additional filters for permit type, activity, and comment/description text
    with b:
        bld_type = st.multiselect(
            "Building type",
            key="bld_type",
            bind="query-params",
            placeholder="Filter by building type",
            options=df.TYPE.drop_duplicates().sort_values(),
            on_change=on_filter_change,
        )
    with c:
        activity = st.multiselect(
            "Activity",
            key="activity",
            bind="query-params",
            placeholder="Filter by activity",
            options=df.BLDB_ACTIVITY_1.drop_duplicates().sort_values(),
            on_change=on_filter_change,
        )
    with d:
        text = st.text_input(
            "Search text",
            key="text",
            bind="query-params",
            placeholder="Filter by description or comment text",
            on_change=on_filter_change,
        )

    # Perform all other filtering locally
    df = df[
        (df.TYPE.isin(bld_type) if bld_type else True)
        & (df.BLDB_ACTIVITY_1.isin(activity) if activity else True)
        & (
            df.DESCRIPTION.str.contains(text, case=False)
            | df.COMMENTS.str.contains(text, case=False)
        )
    ]

    # Optional address + radius filter
    addr_col, rad_col, center_col = st.columns([3, 1, 0.4], vertical_alignment="bottom")
    with addr_col:
        near_address = st.text_input(
            "Near address",
            key="near_address",
            bind="query-params",
            placeholder="Filter near an address (e.g. 101 City Hall Plaza)",
            on_change=on_filter_change,
        )
    addr_coords = (
        geocode_address(near_address.strip()) if near_address.strip() else None
    )
    with rad_col:
        radius_mi = st.selectbox(
            "Radius (miles)",
            key="radius_mi",
            bind="query-params",
            options=[0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0],
            index=2,
            disabled=addr_coords is None,
            on_change=on_filter_change,
        )
    with center_col:
        if st.button(
            "",
            icon=":material/my_location:",
            help="Center map on entered address",
            disabled=addr_coords is None,
            width="stretch",
        ):
            st.session_state.pop("selected_df", None)
            st.query_params.pop("permit", None)
            # Increment map key so Deck.gl remounts at the address initial_view_state
            st.session_state.map_idx = st.session_state.get("map_idx", 0) + 1

    if near_address.strip():
        if addr_coords is None:
            st.warning("Address not found in Durham, NC.")
        else:
            addr_lat, addr_lon = addr_coords
            df = df[haversine_miles(addr_lat, addr_lon, df.lat, df.lon) <= radius_mi]

    st.session_state.df = df
    # Restore permit selection from URL when present and still within active filters
    if "selected_df" not in st.session_state and "permit" in st.query_params:
        matched = df[df.OBJECTID.astype(str) == st.query_params["permit"]]
        if not matched.empty:
            st.session_state.selected_df = matched.iloc[[0]]
    if (
        "selected_df" in st.session_state
        and not st.session_state.selected_df.index.isin(df.index).any()
    ):
        del st.session_state.selected_df
        st.query_params.pop("permit", None)

    a, b = st.columns(2)
    with a:
        # Show whole data frame in a table with a one-click details button
        st.dataframe(
            data=df.assign(_view=":material/visibility:"),
            column_order=[
                "_view",
                "ISSUE_DATE",
                "DESCRIPTION",
                "COMMENTS",
                "TYPE",
                "BLDB_ACTIVITY_1",
                "BLD_Type",
                "Occupancy",
                "PmtStatus",
            ],
            column_config={
                "_view": st.column_config.ButtonColumn(
                    "",
                    width="small",
                    type="tertiary",
                    pinned=True,
                    on_click=on_view_click,
                    key="view_click",
                ),
                "ISSUE_DATE": st.column_config.DatetimeColumn(
                    "Date issued", format="YYYY-MM-DD HH:mm"
                ),
                "DESCRIPTION": "Description",
                "COMMENTS": "Comments",
                "TYPE": "Type",
                "BLDB_ACTIVITY_1": "Activity",
                "BLD_Type": "Building type",
                "Occupancy": "Occupancy",
                "PmtStatus": "Status",
            },
            width="stretch",
            hide_index=True,
            height=360,
            alt="Table of matching Durham building permits",
        )

    # Calculate bounds-based zoom for the table selected subset only
    map_focus_df = (
        st.session_state.selected_df if "selected_df" in st.session_state else df
    )
    if addr_coords is not None and "selected_df" not in st.session_state:
        latitude, longitude = addr_coords
    else:
        latitude = map_focus_df.lat.mean()
        longitude = map_focus_df.lon.mean()
    if pd.isna(latitude) or pd.isna(longitude):
        latitude, longitude, zoom = 35.9940, -78.8986, 11
    else:
        longitude_range = map_focus_df.lon.max() - map_focus_df.lon.min()
        latitude_range = map_focus_df.lat.max() - map_focus_df.lat.min()
        angle = max(longitude_range, latitude_range)
        zoom = (
            min(max(math.log2(360 / angle), 8), 15)
            if angle and not pd.isna(angle)
            else 15
        )

    layers = [
        pdk.Layer(
            "ScatterplotLayer",
            data=df,
            id="scatterplot",
            get_position="[lon, lat]",
            get_color="[255, 90, 255, 160]",
            pickable=True,
            auto_highlight=True,
            get_radius=25,
            radius_min_pixels=4,
            radius_max_pixels=10,
            stroked=True,
            line_width_min_pixels=1,
            get_line_color="[255, 255, 255, 180]",
        ),
    ]
    if addr_coords is not None:
        layers.append(
            pdk.Layer(
                "ScatterplotLayer",
                data=pd.DataFrame([{"lat": addr_coords[0], "lon": addr_coords[1]}]),
                id="address_marker",
                get_position="[lon, lat]",
                get_color="[0, 210, 255, 230]",
                pickable=False,
                get_radius=40,
                radius_min_pixels=7,
                radius_max_pixels=14,
                stroked=True,
                line_width_min_pixels=2,
                get_line_color="[255, 255, 255, 255]",
            )
        )

    # Render a map of all the locations with lat, lon
    deck = pdk.Deck(
        map_style=None,
        initial_view_state=pdk.ViewState(
            latitude=latitude,
            longitude=longitude,
            zoom=zoom,
        ),
        layers=layers,
    )

    with b:
        st.pydeck_chart(
            key=f"map_{st.session_state.get('map_idx', 0)}",
            pydeck_obj=deck,
            selection_mode="single-object",
            on_select=on_map_select,
            width="stretch",
            height=360,
            alt="Map of matching Durham building permit locations",
        )

    # Show the details of the selected permit beneath the table and map
    if "selected_df" in st.session_state:
        row = st.session_state.selected_df.iloc[0]
        with st.container(border=True):
            st.caption(
                f"{row.ISSUE_DATE:%Y-%m-%d %H:%M} · {row.TYPE} · {row.BLDB_ACTIVITY_1} · "
                f"{row.BLD_Type} · {row.Occupancy} · Status: {row.PmtStatus or 'N/A'}"
            )
            st.markdown(f"**Description:** {row.DESCRIPTION or '—'}")
            if row.COMMENTS:
                st.markdown(f"**Comments:** {row.COMMENTS}")
    else:
        st.caption("Click a row's eye icon or a map dot to view permit details.")


if __name__ == "__main__":
    main()

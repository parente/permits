"""Dashboard for Durham, NC building permits.

See https://live-durhamnc.opendata.arcgis.com/datasets/DurhamNC::all-building-permits/about for
data source details.
"""

import math
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pydeck as pdk
import requests
import streamlit as st


@st.cache_data(ttl=3600, refresh_mode="background")
def query(
    date_range: tuple[date, date],
    max_per_page: int = 2000,
    max_pages: int = 100,
) -> pd.DataFrame:
    """Fetches GeoJSON pages of permit data from Durham's ArcGIS server."""
    all_rows = []
    for i in range(max_pages):
        params = {
            "outFields": "ISSUE_DATE,DESCRIPTION,COMMENTS,TYPE,BLDB_ACTIVITY_1,BLD_Type,Occupancy,PmtStatus",
            "outSR": 4326,
            "resultOffset": i * max_per_page,
            "resultRecordCount": max_per_page,
            # https://developers.arcgis.com/rest/services-reference/enterprise/query-feature-service-layer/#date-time-queries
            "where": f"ISSUE_DATE >= TIMESTAMP '{date_range[0]:%Y-%m-%d} 00:00:00' AND ISSUE_DATE <= TIMESTAMP '{date_range[1]:%Y-%m-%d} 23:59:59'",
            "f": "json",
        }
        resp = requests.get(
            "https://webgis2.durhamnc.gov/server/rest/services/PublicServices/Inspections/MapServer/12/query",
            params=params,
        )
        resp.raise_for_status()

        rows = [
            {**row["attributes"], **row.get("geometry", {})}
            for row in resp.json()["features"]
        ]
        all_rows.extend(rows)

        if len(rows) < max_per_page:
            break
    else:
        raise RuntimeError("max_pages exceeded")

    df = pd.DataFrame(all_rows)
    return (
        (
            df.assign(ISSUE_DATE=pd.to_datetime(df.ISSUE_DATE, unit="ms"))
            .rename(columns={"x": "lon", "y": "lat"})
            .sort_values("ISSUE_DATE", ascending=False)
        )
        if len(df)
        else df
    )


def on_view_click() -> None:
    """Updates the selected dataframe row in state when a row's view button is clicked."""
    click = st.session_state.view_click
    st.session_state.selected_df = st.session_state.df.iloc[[click["row"]]]


def on_map_select() -> None:
    """Updates the selected dataframe row in state when a map point is selected."""
    df = st.session_state.df
    if "scatterplot" in st.session_state.map.selection.indices:
        st.session_state.selected_df = df.iloc[
            st.session_state.map.selection.indices["scatterplot"]
        ]
    elif "selected_df" in st.session_state:
        del st.session_state.selected_df


def on_filter_change() -> None:
    """Clears all selections when any of the initial filters change."""
    if "df" in st.session_state:
        del st.session_state.df
    if "selected_df" in st.session_state:
        del st.session_state.selected_df


def main() -> None:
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
    st.session_state.df = df = df[
        (df.TYPE.isin(bld_type) if bld_type else True)
        & (df.BLDB_ACTIVITY_1.isin(activity) if activity else True)
        & (
            df.DESCRIPTION.str.contains(text, case=False)
            | df.COMMENTS.str.contains(text, case=False)
        )
    ]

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
            height=500,
            alt="Table of matching Durham building permits",
        )

    # Calculate bounds-based zoom for the table selected subset only
    map_focus_df = (
        st.session_state.selected_df if "selected_df" in st.session_state else df
    )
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

    # Render a map of all the locations with lat, lon
    deck = pdk.Deck(
        map_style=None,
        initial_view_state=pdk.ViewState(
            latitude=latitude,
            longitude=longitude,
            zoom=zoom,
        ),
        layers=[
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
        ],
    )

    with b:
        st.pydeck_chart(
            key="map",
            pydeck_obj=deck,
            selection_mode="single-object",
            on_select=on_map_select,
            width="stretch",
            alt="Map of matching Durham building permit locations",
        )

    # Show the details of the selected table row or map point in a right-side drawer
    if "selected_df" in st.session_state:
        show_permit_details(st.session_state.selected_df)


@st.dialog("Permit details", position="right")
def show_permit_details(selected_df: pd.DataFrame) -> None:
    """Displays the selected permit's fields in a side drawer."""
    st.table(selected_df.T.astype(str))


if __name__ == "__main__":
    main()

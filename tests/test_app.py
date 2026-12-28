"""Smoke tests for the Durham, NC Permits Streamlit app."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).resolve().parent.parent / "main.py"


def _sample_df() -> pd.DataFrame:
    recent = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=2)
    return pd.DataFrame(
        [
            {
                "OBJECTID": 101,
                "ISSUE_DATE": recent,
                "DESCRIPTION": "New restaurant fit-up",
                "COMMENTS": "Suite 101",
                "TYPE": "NON_RESI",
                "BLDB_ACTIVITY_1": "Interior Alterations",
                "BLD_Type": "Non-Residential",
                "Occupancy": "Assembly (2)",
                "PmtStatus": "Issued",
                "lon": -78.9016,
                "lat": 36.0088,
            },
            {
                "OBJECTID": 102,
                "ISSUE_DATE": recent - timedelta(days=1),
                "DESCRIPTION": "Rear deck replacement",
                "COMMENTS": "",
                "TYPE": "RESI",
                "BLDB_ACTIVITY_1": "Residential - Decks",
                "BLD_Type": "Single Family House",
                "Occupancy": "Single Family",
                "PmtStatus": "Issued",
                "lon": -78.9357,
                "lat": 35.9205,
            },
        ]
    )


def test_app_renders_and_handles_empty_text_filter() -> None:
    df = _sample_df()
    with patch("data.load_year_from_tigris", return_value=df):
        at = AppTest.from_file(APP_PATH).run()
        assert not at.exception
        assert any("2 matching permits" in c.value for c in at.caption)

        text_box = next(t for t in at.text_input if t.key == "text")
        text_box.input("zzzz-no-match-anywhere").run()
        assert not at.exception


def test_app_restores_permit_from_query_param() -> None:
    df = _sample_df()
    with patch("data.load_year_from_tigris", return_value=df):
        at = AppTest.from_file(APP_PATH)
        at.query_params["permit"] = "101"
        at.run()
        assert not at.exception
        assert any("New restaurant fit-up" in m.value for m in at.markdown)


def test_app_clamps_date_range_over_three_years() -> None:
    df = _sample_df()
    with patch("data.load_year_from_tigris", return_value=df) as mock_load:
        at = AppTest.from_file(APP_PATH)
        at.query_params["date_range"] = ["2010-01-01", "2026-12-27"]
        at.run()
        assert not at.exception
        assert any("Date range capped to 3 years" in w.value for w in at.warning)
        loaded_years = {call.args[0] for call in mock_load.call_args_list}
        assert min(loaded_years) >= 2023

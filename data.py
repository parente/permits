"""Shared data-fetching helpers for Durham, NC building permits."""

import time
from datetime import date
from typing import Any

import pandas as pd
import requests

ARCGIS_URL = "https://webgis2.durhamnc.gov/server/rest/services/PublicServices/Inspections/MapServer/12/query"
OUT_FIELDS = (
    "OBJECTID,ISSUE_DATE,DESCRIPTION,COMMENTS,TYPE,BLDB_ACTIVITY_1,"
    "BLD_Type,Occupancy,PmtStatus"
)
USER_AGENT = "durham-permits/0.1 (https://github.com/parente/permits)"


def fetch_arcgis_permits(
    start_date: date,
    end_date: date,
    *,
    max_per_page: int = 2000,
    max_pages: int = 100,
    page_delay: float = 0.25,
    max_retries: int = 3,
    timeout: float = 30.0,
) -> pd.DataFrame:
    """Fetches GeoJSON pages of permit data from Durham's ArcGIS server."""
    all_rows: list[dict[str, Any]] = []
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT

    for i in range(max_pages):
        params: dict[str, str | int] = {
            "outFields": OUT_FIELDS,
            "outSR": 4326,
            "resultOffset": i * max_per_page,
            "resultRecordCount": max_per_page,
            # https://developers.arcgis.com/rest/services-reference/enterprise/query-feature-service-layer/#date-time-queries
            "where": (
                f"ISSUE_DATE >= TIMESTAMP '{start_date:%Y-%m-%d} 00:00:00' "
                f"AND ISSUE_DATE <= TIMESTAMP '{end_date:%Y-%m-%d} 23:59:59'"
            ),
            "f": "json",
        }

        payload = _get_json_with_retry(
            session, params, timeout=timeout, max_retries=max_retries
        )
        if "error" in payload:
            raise RuntimeError(f"ArcGIS query error: {payload['error']}")

        rows = [
            {**row["attributes"], **row.get("geometry", {})}
            for row in payload["features"]
        ]
        all_rows.extend(rows)

        if len(rows) < max_per_page:
            break
        if page_delay > 0:
            time.sleep(page_delay)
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


def _get_json_with_retry(
    session: requests.Session,
    params: dict[str, str | int],
    *,
    timeout: float,
    max_retries: int,
) -> dict[str, Any]:
    """Performs a GET request against ArcGIS with exponential backoff."""
    last_exc: Exception | None = None
    for attempt in range(max_retries):
        try:
            resp = session.get(ARCGIS_URL, params=params, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError) as exc:
            last_exc = exc
            if attempt < max_retries - 1:
                time.sleep(2**attempt)
    assert last_exc is not None
    raise last_exc

"""Shared ArcGIS and Tigris S3 data helpers for Durham, NC building permits.

Reads and writes yearly Parquet partitions at ``permits/{year}.parquet`` using
the standard ``AWS_ACCESS_KEY_ID``, ``AWS_SECRET_ACCESS_KEY``,
``AWS_ENDPOINT_URL_S3``, optional ``AWS_REGION`` (default ``"auto"``), and
``BUCKET_NAME`` environment variables.
"""

from __future__ import annotations

import io
import logging
import math
import os
import time
from datetime import date, timedelta
from typing import TYPE_CHECKING, TypedDict

import boto3
import numpy as np
import pandas as pd
import requests
from botocore.exceptions import ClientError

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client

logger = logging.getLogger(__name__)

ARCGIS_URL = "https://webgis2.durhamnc.gov/server/rest/services/PublicServices/Inspections/MapServer/12/query"
CENSUS_GEOCODER_URL = (
    "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
)
OUT_FIELDS = (
    "OBJECTID,ISSUE_DATE,DESCRIPTION,COMMENTS,TYPE,BLDB_ACTIVITY_1,"
    "BLD_Type,Occupancy,PmtStatus"
)
USER_AGENT = "durham-permits/0.1 (https://github.com/parente/permits)"
FIRST_YEAR = 2007
MAX_DATE_RANGE_DAYS = 365 * 3 + 1
CATEGORY_COLUMNS = ("TYPE", "BLDB_ACTIVITY_1", "BLD_Type", "Occupancy", "PmtStatus")


def _optimize_dtypes(df: pd.DataFrame) -> pd.DataFrame:
    """Casts low-cardinality string columns to category dtype to reduce RAM usage."""
    for col in CATEGORY_COLUMNS:
        if col in df.columns:
            df[col] = df[col].astype("category")
    return df


class ArcGISFeature(TypedDict, total=False):
    """Subset of an ArcGIS feature JSON object."""

    attributes: dict[str, object]
    geometry: dict[str, float]


class ArcGISResponse(TypedDict, total=False):
    """Subset of an ArcGIS MapServer query JSON response."""

    features: list[ArcGISFeature]
    error: object


def year_object_key(year: int) -> str:
    """Returns the S3 object key for a yearly permit Parquet partition."""
    return f"permits/{year}.parquet"


def tigris_configured() -> bool:
    """Returns True when all required Tigris S3 environment variables are set."""
    required = (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_ENDPOINT_URL_S3",
        "BUCKET_NAME",
    )
    return all(os.environ.get(name) for name in required)


def get_s3_client() -> S3Client:
    """Builds a boto3 S3 client configured for Tigris."""
    return boto3.client(
        "s3",
        endpoint_url=os.environ["AWS_ENDPOINT_URL_S3"],
        region_name=os.environ.get("AWS_REGION", "auto"),
        aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
    )


def object_exists(s3: S3Client, bucket: str, key: str) -> bool:
    """Checks whether an object exists in S3/Tigris."""
    try:
        s3.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"404", "NoSuchKey", "NotFound"}:
            return False
        raise


def upload_year_to_tigris(
    s3: S3Client, bucket: str, year: int, df: pd.DataFrame
) -> int:
    """Serializes a yearly DataFrame to Parquet and uploads it to Tigris.

    Returns the serialized byte size.
    """
    buf = io.BytesIO()
    df.to_parquet(buf, index=False, compression="zstd")
    payload = buf.getvalue()
    s3.put_object(
        Bucket=bucket,
        Key=year_object_key(year),
        Body=payload,
        ContentType="application/vnd.apache.parquet",
    )
    return len(payload)


def load_year_from_tigris(year: int) -> pd.DataFrame | None:
    """Loads a yearly permit partition from Tigris.

    Returns ``None`` only when Tigris env vars are unset or the object does not
    exist (404 / NoSuchKey / NotFound). Authentication, authorization, and
    network errors are re-raised so misconfigurations fail loudly.
    """
    if not tigris_configured():
        logger.debug("Tigris not configured; skipping S3 read for %s", year)
        return None
    s3 = get_s3_client()
    bucket = os.environ["BUCKET_NAME"]
    key = year_object_key(year)
    try:
        start = time.monotonic()
        resp = s3.get_object(Bucket=bucket, Key=key)
        df = _optimize_dtypes(pd.read_parquet(io.BytesIO(resp["Body"].read())))
        logger.info(
            "Loaded %d rows for %d from s3://%s/%s in %.2fs",
            len(df),
            year,
            bucket,
            key,
            time.monotonic() - start,
        )
        return df
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"404", "NoSuchKey", "NotFound"}:
            logger.info("Object s3://%s/%s not found (%s)", bucket, key, code)
            return None
        logger.error("Error reading s3://%s/%s (%s)", bucket, key, code)
        raise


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
    all_rows: list[dict[str, object]] = []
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
        # ArcGIS returns HTTP 200 with an "error" payload for query-level failures
        if "error" in payload:
            raise RuntimeError(f"ArcGIS query error: {payload['error']}")

        rows = [
            {**row.get("attributes", {}), **row.get("geometry", {})}
            for row in payload.get("features", [])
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
        _optimize_dtypes(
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
) -> ArcGISResponse:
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
                delay = 2**attempt
                logger.warning(
                    "ArcGIS request failed (attempt %d/%d): %s; retrying in %ds",
                    attempt + 1,
                    max_retries,
                    exc,
                    delay,
                )
                time.sleep(delay)
    assert last_exc is not None
    raise last_exc


def geocode_census_address(
    address: str, *, timeout: float = 10.0
) -> tuple[float, float] | None:
    """Geocodes a Durham, NC street address using the US Census Geocoder."""
    query_addr = address if "durham" in address.lower() else f"{address}, Durham, NC"
    resp = requests.get(
        CENSUS_GEOCODER_URL,
        params={
            "address": query_addr,
            "benchmark": "Public_AR_Current",
            "format": "json",
        },
        timeout=timeout,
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


def clamp_date_range(
    start_date: date, end_date: date, max_days: int = MAX_DATE_RANGE_DAYS
) -> tuple[date, date, bool]:
    """Clamps [start_date, end_date] to at most max_days, preserving end_date.

    Returns ``(clamped_start, end_date, was_clamped)``.
    """
    if (end_date - start_date).days > max_days:
        return end_date - timedelta(days=max_days), end_date, True
    return start_date, end_date, False


def combine_and_filter_years(
    frames: list[pd.DataFrame], start_date: date, end_date: date
) -> pd.DataFrame:
    """Concatenates yearly DataFrames and slices inclusively to [start_date, end_date]."""
    non_empty = [frame for frame in frames if len(frame)]
    if not non_empty:
        return pd.DataFrame()
    df = _optimize_dtypes(pd.concat(non_empty, ignore_index=True))
    start_ts = pd.Timestamp(start_date)
    end_ts = pd.Timestamp(end_date) + pd.Timedelta(days=1)
    return df[df.ISSUE_DATE.between(start_ts, end_ts, inclusive="left")].sort_values(
        "ISSUE_DATE", ascending=False
    )

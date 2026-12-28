"""Unit tests for data.py and prefetch.py."""

import io
from datetime import date
from typing import Any
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
import requests
from botocore.exceptions import ClientError

import data
import prefetch


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, "S3Op")


def _set_tigris_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "id")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://t3.storage.dev")
    monkeypatch.setenv("BUCKET_NAME", "durham-permits")


def _clear_tigris_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_ENDPOINT_URL_S3",
        "AWS_REGION",
        "BUCKET_NAME",
    ):
        monkeypatch.delenv(name, raising=False)


def _parquet_bytes(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    df.to_parquet(buf, index=False, compression="zstd")
    return buf.getvalue()


def test_year_object_key() -> None:
    assert data.year_object_key(2026) == "permits/2026.parquet"
    assert data.year_object_key(2007) == "permits/2007.parquet"


def test_tigris_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_tigris_env(monkeypatch)
    assert data.tigris_configured() is False

    for name in (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_ENDPOINT_URL_S3",
        "BUCKET_NAME",
    ):
        _set_tigris_env(monkeypatch)
        monkeypatch.delenv(name)
        assert data.tigris_configured() is False

    _set_tigris_env(monkeypatch)
    assert data.tigris_configured() is True


def test_get_s3_client_uses_env_and_default_region(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_tigris_env(monkeypatch)
    _set_tigris_env(monkeypatch)

    with patch.object(data.boto3, "client") as mock_client:
        data.get_s3_client()
        mock_client.assert_called_once_with(
            "s3",
            endpoint_url="https://t3.storage.dev",
            region_name="auto",
            aws_access_key_id="id",
            aws_secret_access_key="secret",
        )

    monkeypatch.setenv("AWS_REGION", "us-east-1")
    with patch.object(data.boto3, "client") as mock_client:
        data.get_s3_client()
        assert mock_client.call_args.kwargs["region_name"] == "us-east-1"


def test_object_exists(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_tigris_env(monkeypatch)
    fake_s3 = MagicMock()

    assert data.object_exists(fake_s3, "b", "permits/2026.parquet") is True
    fake_s3.head_object.assert_called_once_with(Bucket="b", Key="permits/2026.parquet")

    for code in ("404", "NoSuchKey", "NotFound"):
        fake_s3.head_object.side_effect = _client_error(code)
        assert data.object_exists(fake_s3, "b", "permits/2026.parquet") is False

    fake_s3.head_object.side_effect = _client_error("AccessDenied")
    with pytest.raises(ClientError):
        data.object_exists(fake_s3, "b", "permits/2026.parquet")


def test_upload_year_to_tigris() -> None:
    df = pd.DataFrame([{"OBJECTID": 1, "DESCRIPTION": "Deck"}])
    fake_s3 = MagicMock()

    size = data.upload_year_to_tigris(fake_s3, "durham-permits", 2026, df)
    assert size > 0
    kwargs = fake_s3.put_object.call_args.kwargs
    assert kwargs["Bucket"] == "durham-permits"
    assert kwargs["Key"] == "permits/2026.parquet"
    assert kwargs["ContentType"] == "application/vnd.apache.parquet"
    assert len(kwargs["Body"]) == size
    roundtrip = pd.read_parquet(io.BytesIO(kwargs["Body"]))
    assert roundtrip.to_dict(orient="records") == [
        {"OBJECTID": 1, "DESCRIPTION": "Deck"}
    ]


def test_load_year_from_tigris_unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_tigris_env(monkeypatch)
    with patch.object(data, "get_s3_client") as mock_s3:
        assert data.load_year_from_tigris(2026) is None
        mock_s3.assert_not_called()


def test_load_year_from_tigris_happy_path(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_tigris_env(monkeypatch)
    expected = pd.DataFrame([{"OBJECTID": 42, "DESCRIPTION": "Kitchen"}])
    raw = _parquet_bytes(expected)

    fake_s3 = MagicMock()
    fake_s3.get_object.return_value = {"Body": io.BytesIO(raw)}

    with patch.object(data, "get_s3_client", return_value=fake_s3):
        result = data.load_year_from_tigris(2026)

    fake_s3.get_object.assert_called_once_with(
        Bucket="durham-permits", Key="permits/2026.parquet"
    )
    assert result is not None
    pd.testing.assert_frame_equal(result, expected)


@pytest.mark.parametrize("code", ["404", "NoSuchKey", "NotFound"])
def test_load_year_from_tigris_returns_none_when_missing(
    monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    _set_tigris_env(monkeypatch)
    fake_s3 = MagicMock()
    fake_s3.get_object.side_effect = _client_error(code)

    with patch.object(data, "get_s3_client", return_value=fake_s3):
        assert data.load_year_from_tigris(2026) is None


def test_load_year_from_tigris_propagates_auth_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_tigris_env(monkeypatch)
    fake_s3 = MagicMock()
    fake_s3.get_object.side_effect = _client_error("AccessDenied")

    with (
        patch.object(data, "get_s3_client", return_value=fake_s3),
        pytest.raises(ClientError),
    ):
        data.load_year_from_tigris(2026)


def test_fetch_arcgis_permits_paginates_and_normalizes() -> None:
    page1 = {
        "features": [
            {
                "attributes": {"OBJECTID": 1, "ISSUE_DATE": 1_700_000_000_000},
                "geometry": {"x": -78.9, "y": 36.0},
            },
            {
                "attributes": {"OBJECTID": 2, "ISSUE_DATE": 1_700_100_000_000},
                "geometry": {"x": -78.8, "y": 35.9},
            },
        ]
    }
    page2 = {
        "features": [
            {
                "attributes": {"OBJECTID": 3, "ISSUE_DATE": 1_700_200_000_000},
                "geometry": {"x": -78.7, "y": 35.8},
            }
        ]
    }
    with (
        patch.object(data, "_get_json_with_retry", side_effect=[page1, page2]) as get,
        patch.object(data.time, "sleep") as sleep,
    ):
        df = data.fetch_arcgis_permits(
            date(2026, 1, 1), date(2026, 1, 31), max_per_page=2, page_delay=0.1
        )

    assert get.call_count == 2
    assert get.call_args_list[0].args[1]["resultOffset"] == 0
    assert get.call_args_list[1].args[1]["resultOffset"] == 2
    assert (
        "2026-01-01 00:00:00" in get.call_args_list[0].args[1]["where"]
        and "2026-01-31 23:59:59" in get.call_args_list[0].args[1]["where"]
    )
    sleep.assert_called_once_with(0.1)
    assert list(df["OBJECTID"]) == [3, 2, 1]
    assert list(df["lon"]) == [-78.7, -78.8, -78.9]
    assert list(df["lat"]) == [35.8, 35.9, 36.0]
    assert pd.api.types.is_datetime64_any_dtype(df["ISSUE_DATE"])


def test_fetch_arcgis_permits_empty_and_max_pages() -> None:
    with patch.object(data, "_get_json_with_retry", return_value={"features": []}):
        df = data.fetch_arcgis_permits(date(2026, 1, 1), date(2026, 1, 2))
        assert df.empty

    full_page = {
        "features": [{"attributes": {"OBJECTID": 1, "ISSUE_DATE": 0}, "geometry": {}}]
    }
    with (
        patch.object(data, "_get_json_with_retry", return_value=full_page),
        pytest.raises(RuntimeError, match="max_pages exceeded"),
    ):
        data.fetch_arcgis_permits(
            date(2026, 1, 1), date(2026, 1, 2), max_per_page=1, max_pages=1
        )


def test_fetch_arcgis_permits_raises_on_error_payload() -> None:
    error_payload: dict[str, Any] = {"error": {"code": 500, "message": "boom"}}
    with (
        patch.object(data, "_get_json_with_retry", return_value=error_payload),
        pytest.raises(RuntimeError, match="ArcGIS query error"),
    ):
        data.fetch_arcgis_permits(date(2026, 1, 1), date(2026, 1, 2))


def test_get_json_with_retry_succeeds_and_exhausts() -> None:
    session = MagicMock()
    good_resp = MagicMock()
    good_resp.json.return_value = {"features": []}
    session.get.side_effect = [requests.ConnectionError("transient"), good_resp]

    with patch.object(data.time, "sleep") as sleep:
        res = data._get_json_with_retry(
            session, {"f": "json"}, timeout=5.0, max_retries=3
        )
    assert res == {"features": []}
    sleep.assert_called_once_with(1)
    assert session.get.call_count == 2

    session.get.side_effect = requests.Timeout("down")
    with (
        patch.object(data.time, "sleep") as sleep,
        pytest.raises(requests.Timeout),
    ):
        data._get_json_with_retry(session, {"f": "json"}, timeout=5.0, max_retries=3)
    assert [c.args[0] for c in sleep.call_args_list] == [1, 2]


def test_resolve_years_modes() -> None:
    nightly = prefetch.parse_args(["--mode", "nightly"])
    assert prefetch.resolve_years(nightly, 2026) == [2025, 2026]

    weekly = prefetch.parse_args(["--mode", "weekly"])
    assert prefetch.resolve_years(weekly, 2026) == [2023, 2024, 2025, 2026]

    backfill = prefetch.parse_args(["--mode", "backfill"])
    assert prefetch.resolve_years(backfill, 2026) == list(range(2007, 2027))

    explicit = prefetch.parse_args(["--years", "2024", "2022", "2024"])
    assert prefetch.resolve_years(explicit, 2026) == [2022, 2024]


def test_prefetch_main_requires_config_unless_dry_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_tigris_env(monkeypatch)
    assert prefetch.main(["--years", "2026"]) == 1

    sample = pd.DataFrame([{"OBJECTID": 1}])
    with (
        patch.object(prefetch, "fetch_arcgis_permits", return_value=sample),
        patch.object(prefetch, "upload_year_to_tigris") as upload,
    ):
        assert prefetch.main(["--years", "2026", "--dry-run"]) == 0
        upload.assert_not_called()


def test_prefetch_main_backfill_skips_existing_unless_force(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_tigris_env(monkeypatch)
    fake_s3 = MagicMock()
    sample = pd.DataFrame([{"OBJECTID": 1}])

    with (
        patch.object(prefetch, "get_s3_client", return_value=fake_s3),
        patch.object(prefetch, "resolve_years", return_value=[2025, 2026]),
        patch.object(prefetch, "object_exists", side_effect=[True, False]),
        patch.object(prefetch, "fetch_arcgis_permits", return_value=sample) as fetch,
        patch.object(prefetch, "upload_year_to_tigris", return_value=123) as upload,
    ):
        assert prefetch.main(["--mode", "backfill"]) == 0
        fetch.assert_called_once_with(date(2026, 1, 1), date(2026, 12, 31))
        upload.assert_called_once_with(fake_s3, "durham-permits", 2026, sample)

    with (
        patch.object(prefetch, "get_s3_client", return_value=fake_s3),
        patch.object(prefetch, "resolve_years", return_value=[2025]),
        patch.object(prefetch, "object_exists") as exists,
        patch.object(prefetch, "fetch_arcgis_permits", return_value=sample),
        patch.object(prefetch, "upload_year_to_tigris", return_value=123) as upload,
    ):
        assert prefetch.main(["--mode", "backfill", "--force"]) == 0
        exists.assert_not_called()
        upload.assert_called_once()


def test_prefetch_main_handles_empty_and_fetch_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_tigris_env(monkeypatch)
    fake_s3 = MagicMock()

    with (
        patch.object(prefetch, "get_s3_client", return_value=fake_s3),
        patch.object(
            prefetch,
            "fetch_arcgis_permits",
            side_effect=[pd.DataFrame(), RuntimeError("boom")],
        ),
        patch.object(prefetch, "upload_year_to_tigris") as upload,
    ):
        assert prefetch.main(["--years", "2025", "2026"]) == 1
        upload.assert_not_called()


def test_geocode_census_address() -> None:
    hit = MagicMock()
    hit.json.return_value = {
        "result": {"addressMatches": [{"coordinates": {"x": -78.9, "y": 36.0}}]}
    }
    miss = MagicMock()
    miss.json.return_value = {"result": {"addressMatches": []}}

    with patch.object(data.requests, "get", return_value=hit) as mock_get:
        assert data.geocode_census_address("101 City Hall Plaza") == (36.0, -78.9)
        assert (
            mock_get.call_args.kwargs["params"]["address"]
            == "101 City Hall Plaza, Durham, NC"
        )
        assert data.geocode_census_address("101 Main St, Durham, NC") == (36.0, -78.9)
        assert (
            mock_get.call_args.kwargs["params"]["address"] == "101 Main St, Durham, NC"
        )

    with patch.object(data.requests, "get", return_value=miss):
        assert data.geocode_census_address("nowhere") is None


def test_haversine_miles() -> None:
    lats = pd.Series([35.9940, 36.0085, 36.0085])
    lons = pd.Series([-78.8986, -78.8986, -78.9165])
    dists = data.haversine_miles(35.9940, -78.8986, lats, lons)
    assert dists.iloc[0] == pytest.approx(0.0, abs=1e-6)
    # 0.0145 degrees of latitude is ~1.002 miles
    assert dists.iloc[1] == pytest.approx(1.002, abs=0.01)
    # Diagonal point exercises both latitude and longitude terms (~1.415 miles)
    assert dists.iloc[2] == pytest.approx(1.415, abs=0.01)


def test_combine_and_filter_years() -> None:
    assert (
        data.combine_and_filter_years([], date(2026, 1, 1), date(2026, 1, 31)).empty
        is True
    )
    f1 = pd.DataFrame(
        [
            {"OBJECTID": 1, "ISSUE_DATE": pd.Timestamp("2025-12-31 23:59:59")},
            {"OBJECTID": 2, "ISSUE_DATE": pd.Timestamp("2026-01-01 00:00:00")},
        ]
    )
    f2 = pd.DataFrame(
        [
            {"OBJECTID": 3, "ISSUE_DATE": pd.Timestamp("2026-01-15 12:00:00")},
            {"OBJECTID": 4, "ISSUE_DATE": pd.Timestamp("2026-01-16 00:00:00")},
        ]
    )
    result = data.combine_and_filter_years(
        [f1, pd.DataFrame(), f2], date(2026, 1, 1), date(2026, 1, 15)
    )
    assert list(result["OBJECTID"]) == [3, 2]


def test_clamp_date_range() -> None:
    end = date(2026, 12, 27)
    start_ok = date(2026, 9, 28)
    assert data.clamp_date_range(start_ok, end) == (start_ok, end, False)

    exact = date(2023, 12, 27)
    assert data.clamp_date_range(exact, end) == (exact, end, False)

    too_wide = date(2015, 1, 1)
    clamped_start, clamped_end, was_clamped = data.clamp_date_range(too_wide, end)
    assert was_clamped is True
    assert clamped_end == end
    assert (clamped_end - clamped_start).days == data.MAX_DATE_RANGE_DAYS

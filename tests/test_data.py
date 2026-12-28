"""Unit tests for data.py and prefetch.py."""

from datetime import date
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

import data
import prefetch


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, "GetObject")


def test_year_object_key() -> None:
    assert data.year_object_key(2026) == "permits/2026.parquet"


def test_tigris_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_ENDPOINT_URL_S3",
        "BUCKET_NAME",
    ):
        monkeypatch.delenv(name, raising=False)
    assert data.tigris_configured() is False

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "id")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://t3.storage.dev")
    monkeypatch.setenv("BUCKET_NAME", "durham-permits")
    assert data.tigris_configured() is True


def test_load_year_from_tigris_returns_none_on_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "id")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://t3.storage.dev")
    monkeypatch.setenv("BUCKET_NAME", "durham-permits")

    fake_s3 = MagicMock()
    fake_s3.get_object.side_effect = _client_error("NoSuchKey")

    with patch.object(data, "get_s3_client", return_value=fake_s3):
        assert data.load_year_from_tigris(2026) is None


def test_load_year_from_tigris_propagates_auth_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "id")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://t3.storage.dev")
    monkeypatch.setenv("BUCKET_NAME", "durham-permits")

    fake_s3 = MagicMock()
    fake_s3.get_object.side_effect = _client_error("AccessDenied")

    with (
        patch.object(data, "get_s3_client", return_value=fake_s3),
        pytest.raises(ClientError),
    ):
        data.load_year_from_tigris(2026)


def test_fetch_arcgis_permits_raises_on_error_payload() -> None:
    error_payload: dict[str, Any] = {"error": {"code": 500, "message": "boom"}}
    with (
        patch.object(data, "_get_json_with_retry", return_value=error_payload),
        pytest.raises(RuntimeError, match="ArcGIS query error"),
    ):
        data.fetch_arcgis_permits(date(2026, 1, 1), date(2026, 1, 2))


def test_resolve_years_modes() -> None:
    nightly = prefetch.parse_args(["--mode", "nightly"])
    assert prefetch.resolve_years(nightly, 2026) == [2025, 2026]

    weekly = prefetch.parse_args(["--mode", "weekly"])
    assert prefetch.resolve_years(weekly, 2026) == [2023, 2024, 2025, 2026]

    backfill = prefetch.parse_args(["--mode", "backfill"])
    assert prefetch.resolve_years(backfill, 2026) == list(range(2007, 2027))

    explicit = prefetch.parse_args(["--years", "2024", "2022", "2024"])
    assert prefetch.resolve_years(explicit, 2026) == [2022, 2024]

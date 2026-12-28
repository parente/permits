"""Prefetches yearly Durham, NC building permit Parquet partitions to Tigris S3."""

import argparse
import io
import os
import sys
from datetime import UTC, date, datetime

from data import (
    FIRST_YEAR,
    fetch_arcgis_permits,
    get_s3_client,
    object_exists,
    tigris_configured,
    upload_year_to_tigris,
    year_object_key,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parses CLI arguments for the prefetch job."""
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument(
        "--mode",
        choices=("nightly", "weekly", "backfill"),
        help=(
            "nightly: current + previous year; "
            "weekly: current - 3 through current year; "
            f"backfill: {FIRST_YEAR} through current year (skips existing unless --force)."
        ),
    )
    target.add_argument(
        "--years",
        type=int,
        nargs="+",
        metavar="YYYY",
        help="Explicit list of calendar years to refresh.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing objects even in backfill mode.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch from ArcGIS and report Parquet sizes without uploading.",
    )
    return parser.parse_args(argv)


def resolve_years(args: argparse.Namespace, current_year: int) -> list[int]:
    """Resolves the ordered list of calendar years to process."""
    if args.years:
        return sorted(set(args.years))
    if args.mode == "nightly":
        return [current_year - 1, current_year]
    if args.mode == "weekly":
        return list(range(current_year - 3, current_year + 1))
    return list(range(FIRST_YEAR, current_year + 1))


def main(argv: list[str] | None = None) -> int:
    """Runs the prefetch job for the requested years."""
    args = parse_args(argv)
    current_year = datetime.now(UTC).year
    years = resolve_years(args, current_year)

    if not args.dry_run and not tigris_configured():
        print(
            "Missing required Tigris env vars "
            "(AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_ENDPOINT_URL_S3, BUCKET_NAME).",
            file=sys.stderr,
        )
        return 1

    s3 = None if args.dry_run else get_s3_client()
    bucket = "" if args.dry_run else os.environ["BUCKET_NAME"]
    skip_existing = args.mode == "backfill" and not args.force

    failures = 0
    for year in years:
        key = year_object_key(year)
        if skip_existing and s3 is not None and object_exists(s3, bucket, key):
            print(f"[{year}] skip existing s3://{bucket}/{key}")
            continue

        start = date(year, 1, 1)
        end = date(year, 12, 31)
        try:
            df = fetch_arcgis_permits(start, end)
        except Exception as exc:
            print(f"[{year}] ERROR fetching from ArcGIS: {exc}", file=sys.stderr)
            failures += 1
            continue

        if df.empty:
            print(
                f"[{year}] SKIP empty ArcGIS response (preserving any existing object)",
                file=sys.stderr,
            )
            failures += 1
            continue

        if args.dry_run:
            buf = io.BytesIO()
            df.to_parquet(buf, index=False, compression="zstd")
            size_kb = len(buf.getvalue()) / 1024
            print(f"[{year}] dry-run: {len(df)} rows, {size_kb:.1f} KiB -> {key}")
            continue

        assert s3 is not None
        size_bytes = upload_year_to_tigris(s3, bucket, year, df)
        print(
            f"[{year}] uploaded {len(df)} rows "
            f"({size_bytes / 1024:.1f} KiB) -> s3://{bucket}/{key}"
        )

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

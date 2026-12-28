# AGENTS.md

Guidance for coding agents working in this repository.

## Architecture

- **`main.py`** — Streamlit app (`st.dataframe` + `pydeck` map + compact bottom detail panel).
  - Filters (`date_range`, `bld_type`, `activity`, `text`, `near_address`, `radius_mi`) are bound to URL query params via `bind="query-params"`; the selected permit's `OBJECTID` syncs to `?permit=`.
  - Address proximity uses the free US Census Geocoder (`@st.cache_data(ttl=86400)`) and haversine distance.
  - Clicking the center button increments `st.session_state.map_idx` so Deck.gl remounts at the address `initial_view_state`.
  - `.streamlit/config.toml` enables `headless = true` and `enableAgentApi = true` (experimental MCP/agent API).
- **`data.py`** — Shared ArcGIS and Tigris S3 helpers:
  - `fetch_arcgis_permits(start_date, end_date)` paginates Durham's public ArcGIS MapServer (`MapServer/12/query`, `outSR=4326`) with a polite `User-Agent`, `0.25s` page delay, timeouts, and exponential backoff. Raises on ArcGIS HTTP-200 `"error"` payloads.
  - `load_year_from_tigris(year)` reads `permits/{year}.parquet` via `boto3` when `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ENDPOINT_URL_S3`, and `BUCKET_NAME` are set (`AWS_REGION` defaults to `"auto"`). Returns `None` only when unconfigured or on `404`/`NoSuchKey`/`NotFound`; auth/network errors propagate loudly.
- **`prefetch.py`** — CLI run by GitHub Actions (and `just prefetch-dry-run`):
  - Modes: `nightly` (`current_year - 1`..`current_year`), `weekly` (`current_year - 3`..`current_year`), `backfill` (`2007`..`current_year`, skips existing keys unless `--force`), plus `--years` and `--dry-run`.
  - Writes zstd-compressed Parquet partitions and skips empty ArcGIS responses so existing data is never clobbered.

## Data Flow & Caching

- `main.py` caches per calendar year via `@st.cache_data(ttl=3600, refresh_mode="background") def load_year(year)`.
- Production (Fly.io) uses a **read-only** Tigris key (`https://t3.storage.dev`, bucket in `iad`); GitHub Actions uses a separate **write** key (`TIGRIS_*` secrets).
- Local dev without Tigris env vars automatically falls back to live ArcGIS.
- Partitions older than 3 years are treated as an immutable archive after the initial backfill.

## Tooling & Quality

- **Python 3.14 / `uv`** (`uv sync`, `uv add`, `uv run` — do not use `pip`).
- **Checks** (`just check`): `uv run ruff check .`, `uv run ruff format --check .`, `uv run ty check .`.
  - Ruff selects `E`, `F`, `I`, `UP`, `B`, `SIM` with `E501` ignored. `ty` is enforced in CI.
- **Tests** (`just test`): `uv run pytest` runs unit tests (`tests/test_data.py`) and `AppTest` smoke tests (`tests/test_app.py`). Runs in CI alongside `ruff` and `ty`.
- **Mutation testing**: `uv run mutmut run` (configured in `pyproject.toml` under `[tool.mutmut]` for `data.py` and `prefetch.py`); inspect survivors with `uv run mutmut results` / `uv run mutmut show <name>`. Follow `.agents/skills/mutation-testing` when refining tests with `mutmut`.
- **Run locally**: `just run`. **Dry-run prefetch**: `just prefetch-dry-run`.
- If `.agents/skills/developing-with-streamlit` is present (`just skills`), follow its guidance when editing Streamlit UI/state/caching code.

## Deployment & CI/CD

- **Hosting**: Fly.io (`fly.toml`, app `durham-permits`, region `iad`, port `8501`, `auto_stop_machines = "stop"`).
- **Container**: `Dockerfile` (`python:3.14-slim` + `uv`, copies `.streamlit/`, `data.py`, `main.py`).
- **Workflows**:
  - `.github/workflows/fly-deploy.yml` — runs `ruff`/`ty` and deploys to Fly.io on pushes to `main`.
  - `.github/workflows/prefetch-permits.yml` — nightly (`0 5 * * *` UTC) and weekly (`0 6 * * 0` UTC) Tigris refreshes, plus `workflow_dispatch` for backfills.

## Git

- Use [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/) (`feat:`, `fix:`, `refactor:`, `chore:`, `ci:`, `docs:`, etc.).

# AGENTS.md

Guidance for coding agents working in this repository.

## Project Overview

Single-file Streamlit app (`main.py`) for browsing City of Durham, NC building permits fetched from Durham's public ArcGIS MapServer REST API.

## Environment & Tooling

- **Python**: `3.14` (see `.python-version` and `pyproject.toml`).
- **Package manager**: `uv` with `uv.lock` (`[tool.uv] package = false`). Use `uv sync`, `uv add`, and `uv run`—do not use `pip`.
- **Task runner**: `Justfile` wraps common workflows:
  - `just sync` — install/sync dependencies into `.venv` (`uv sync`)
  - `just run` — start the local Streamlit server (`uv run streamlit run main.py`)
  - `just check` — run `ruff check .`, `ruff format --check .`, and `ty check .`
  - `just skills` — install the version-matched Streamlit skill symlink into `.agents/skills/developing-with-streamlit` (gitignored)

## Code Quality & Conventions

- Keep `uv run ruff check .`, `uv run ruff format --check .`, and `uv run ty check .` passing after edits.
- Ruff lint selects `E`, `F`, `I`, `UP`, `B`, `SIM` with `E501` ignored (formatting handles line wrapping).
- Annotate functions with type hints (`ty check .` is enforced in CI).
- If `.agents/skills/developing-with-streamlit` is present, follow its guidance when editing Streamlit UI/state/caching code.

## Deployment & CI/CD

- **Hosting**: Fly.io (`fly.toml`, app `durham-permits`, primary region `iad`, port `8501`).
- **Container**: `Dockerfile` (`python:3.14-slim` + `uv`, running `streamlit run main.py` with `.streamlit/config.toml` setting `headless = true`).
- **CI/CD**: `.github/workflows/fly-deploy.yml` runs `ruff` and `ty` checks on pushes to `main` and deploys to Fly.io via `flyctl deploy --remote-only`.

## Git

- Use [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/) for commit messages (`feat:`, `fix:`, `chore:`, `build:`, `ci:`, `docs:`, etc.).

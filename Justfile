# List targets
help:
	@just --list --unsorted

# Clean the source tree
clean:
	rm -rf .venv

# Run a local dev copy
run:
	uv run streamlit run main.py

# Sync dependencies into the local virtualenv
sync:
	uv sync

# Run linting, formatting, and type checks
check:
	uv run ruff check .
	uv run ruff format --check .
	uv run ty check .

# Run unit and Streamlit smoke tests
test:
	uv run pytest

# Run a dry-run prefetch for the current and previous year
prefetch-dry-run:
	uv run python prefetch.py --mode nightly --dry-run

# Install project-level Streamlit agent skills
skills:
	uv run streamlit skills --yes

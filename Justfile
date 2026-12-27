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

# Install project-level Streamlit agent skills
skills:
	uv run streamlit skills --yes

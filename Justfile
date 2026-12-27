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

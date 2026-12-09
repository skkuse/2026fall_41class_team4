"""Refresh the offline visitor map from the current SQLite database."""

from pathlib import Path
from runpy import run_path


if __name__ == "__main__":
    run_path(str(Path(__file__).resolve().parents[1] / "discovery_export.py"), run_name="__main__")

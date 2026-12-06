"""Shim so `python -m src.cli` still works via `python cli.py` alias? Actually provide root shim."""
from src.cli import app

if __name__ == "__main__":
    app()

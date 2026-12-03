"""Alias entry point: `python harness.py` behaves exactly like `python serve.py`."""

from serve import main, solve  # noqa: F401  (re-exported on purpose)

if __name__ == "__main__":
  main()

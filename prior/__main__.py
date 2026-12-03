"""`python -m prior` is the same entry point as `python -m prior.cli`."""

from prior.cli.main import main

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())

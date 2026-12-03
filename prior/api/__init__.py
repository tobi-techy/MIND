"""HTTP API over the SQLite store. Postgres is not served here."""

from prior.api.app import create_app

__all__ = ["create_app"]

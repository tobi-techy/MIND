# console

Typed data client for the Prior console. It reads the public API and returns empty, loading, and error as data. It is not a visual app, and it has no private endpoints.

`prior` is not on main. This package does not import it. The models follow spec sections 2, 6, and 11 until the store owner publishes the spine types.

The repo root must be on `PYTHONPATH`. `pyproject.toml` is owned elsewhere and does not install this package yet.

```python
from datetime import datetime, timezone

from console import CaseFilters, ConsoleClient, ReadQuery, View, load_cases

client = ConsoleClient(api_key)
query = ReadQuery(as_of=datetime(2026, 11, 30, tzinfo=timezone.utc))
screen = load_cases(client, query, CaseFilters(needs_review=True))
```

`View.loading()` is the state a caller holds while a read is in flight. The loaders themselves return `empty`, `ready`, or `error`.

Every read takes `as_of` and sends it as a query parameter. The client does not drop rows locally. Point-in-time filtering is the store's job.

Reads:

| Call | Path |
|---|---|
| `list_cases` / `load_cases` | `GET /cases` |
| `get_case` / `load_case` | `GET /cases/{id}` |
| `list_memory` / `load_memory` | `GET /memory` |
| `eval_summary` / `load_eval_summary` | `GET /evals/latest` or `GET /evals/{id}` |
| `list_keys` / `load_keys` | `GET /keys` |

List responses are `{ "items": [...], "next_cursor": null }`. Section 6.1 names `next_cursor` and does not name the array key; `items` is this client's contract until the spine publishes one.

The key is an `Authorization: Bearer` header. It is not put in the URL, and `agent_id` is not sent. Redirects are not followed. A missing case is an error, not an empty screen. An empty list is `empty`.

Subject on the query is sent for cases and memory. It is not sent for one case, an eval summary, or keys. A subject on those screens is a shell filter the endpoint does not accept, so the loader ignores it rather than inventing a parameter.

Out of scope: visual design, auth and session, writes, replay, promote, and any path that is not one of the five reads.

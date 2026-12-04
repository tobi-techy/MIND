# Prior console

A static console for the Prior API. Plain ES modules, no framework, no build step, no
dependency: `python -m http.server` serves it as-is.

Every request goes through [`api.js`](api.js), which holds the console's only route table.
Nothing else in `console/` names an API path, and `tests/test_console_routes.py` holds that
table against the paths FastAPI actually mounts, so the console cannot call a route that
does not exist.

## Run it

Start the API with a store that holds cases:

```sh
PYTHONPATH=. .venv/bin/python -m prior.api --db ~/.capy/work/console/rich.db --port 8000
```

Serve the console on the port the API allows by default for CORS (`http://localhost:3000`):

```sh
python -m http.server 3000 -d console
```

Open <http://localhost:3000>. A different origin needs `PRIOR_CONSOLE_ORIGIN` set on the API.

The console needs a key. Issuing one through the API itself needs an existing key with the
`admin` scope, so for a fresh store use the CLI or the store:

```sh
PYTHONPATH=. .venv/bin/python -c "from prior.store.sqlite import Store; from datetime import datetime, timezone; row, secret = Store('~/.capy/work/console/rich.db').issue_key(name='console', env='test', scopes=('record','recall','read','admin'), agent_id='ag_replay_spot', synthetic=False, now=datetime.now(timezone.utc)); print(secret)"
```

Paste the token into **Settings** and save. It stays in this browser's localStorage
(`prior.console.v1`); nothing else stores it. Keys created on the **API keys** page show
their token exactly once, at creation, and that page offers to save it here.

## Screens

| Hash | Screen | Calls |
| --- | --- | --- |
| `#/overview` | Overview: KPIs, memory health, needs-review, latest eval, recent decisions | `GET /overview`, `GET /cases?needs_review=true`, `GET /rules?status=proposed`, `GET /evals/latest` |
| `#/cases` | Cases: filterable decision list with cursor paging | `GET /cases` |
| `#/cases/{id}` | Case: what it Saw, what it Decided and when, what it Checked back, recall log, lineage, lookahead replay | `GET /cases/{id}`, `GET /cases/{id}/lineage`, `POST /cases/{id}/replay` |
| `#/evals` | Evals: the stored report's arms, holdout totals and with-vs-without deltas | `GET /evals/latest` |
| `#/memory` | Memory: rule versions, their stats and versions, approve/pause/promote/revoke | `GET /rules`, `GET /rules/{id}`, `GET /memory`, `POST /rules/{id}/approve|pause`, `POST /memory/{id}/promote|revoke` |
| `#/subjects` | Subjects and one subject's stats, rules and cases | `GET /subjects`, `GET /subjects/{id}`, `GET /cases?subject=` |
| `#/checkbacks` | Check-backs: the scheduled reads behind each settled case | `GET /checkbacks` |
| `#/adapters` | Adapters: each data adapter and its last read | `GET /adapters` |
| `#/keys` | API keys: list, create, revoke, usage per day | `GET /keys`, `POST /keys`, `POST /keys/{id}/revoke`, `GET /usage` |
| `#/recall` | Recall: post a snapshot and read the memory the API would have retrieved | `POST /recall` |
| `#/settings` | Settings: base URL, saved keys, health probe | `GET /health`, `GET /keys` |

`as_of` is a top-bar control and is sent on every request that accepts it. The agent switcher
and the env chip reflect the saved key, because the API binds both to the key rather than to a
request parameter.

## Rules this console follows

- **Nothing is computed that the API did not return.** A missing field renders as `—`, never as
  `0`, `n/a`, or a plausible-looking substitute. Money, percentages, counts and instants all go
  through the formatters in `ui.js`, which return the dash for `null`.
- **Every instant is printed exactly as returned.** `decided_at`, `recorded_at`, `known_at`,
  `due_at`, `settled_at` and `valid_from` are labelled by name and carry the raw ISO string in a
  `title`, so a read time is never mistaken for a schedule.
- **The Overview period comes from the response.** The selector asks for `window=24h|7d|30d`;
  what the card shows is the `window` field the response answered for.
- **Empty states name the route that returned nothing**, with a Reload action, so an empty
  store reads as an empty store and not as a broken page.
- **"Data by Coingecko API"** appears in the shell footer and on every page that shows market
  data.
- **Raw responses are shown whole up to 20,000 characters.** Every page ends in a collapsed
  `Raw response` block. A larger body prints its first 20,000 characters and the summary says
  how long the whole body was, so a truncated view never looks like the whole answer.
- **Sample switch, off by default.** Each page's toolbar switch applies that page's documented
  sample request (`limit=3` on list pages, `window=24h` on Overview, the sample snapshot on
  Recall, the sample base URL on Settings). It changes the request, never the response, and it
  starts off on every load: a fresh page reads the store as it is and shows an empty state where
  the store is empty.

## Known limits

- **Token logos.** Rows show a first-letter avatar with the mint in a tooltip. Resolving a mint
  to a CoinGecko logo needs a CoinGecko key in the browser, which this console does not hold.
- **Check-back retry.** The Retry button is disabled with its reason: the API exposes no retry
  route for a check-back.
- **Two routes are slow by nature.** `GET /adapters` probes each upstream source on the server
  (about 30 s against a 542-case store) and `GET /overview` aggregates the whole store (about
  100 s). Both pages say so before the spinner. Every other page answers in under a second.
- **Evals is one report, not a history.** `GET /evals/latest` is the only eval route that exists,
  so the Evals page shows the single report visible at this `as_of` and names the `404` when there
  is none. Per-run history waits on `/evals/runs` and `/models`; until then the page has no
  baseline-vs-memory time series to draw, and it does not draw one.

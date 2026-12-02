# TraceMind

Python library for point-in-time episode traces and a deterministic checklist. Import it into an agent. TraceMind does not place trades.

`decide(context, memories)` is the decision. It is deterministic given the context and the memory list. Baseline is the same call with `memories=[]`. A later phase can pass skills without rewriting the checklist. Hard declines are not overridable.

Thresholds, written down before any held-out run: liquidity under 15000 USD, token age under 48 hours. They are not tuned on a holdout.

A fact with no `as_of` is absent. It is not treated as current.

## Install

Python 3.11 or newer. The only runtime dependency is pydantic 2.14.4.

```bash
python -m venv .venv
.venv/bin/pip install -e .
```

## Decide

```python
from datetime import datetime, timezone

from tracemind import Context, Fact, decide

when = datetime(2025, 6, 1, tzinfo=timezone.utc)
context = Context(
    mint="<mint>",
    synthetic=False,
    decision_time=when,
    facts={
        "mint_authority_active": Fact(value=False, as_of=when),
        "freeze_authority_active": Fact(value=False, as_of=when),
        "liquidity_usd": Fact(value=20_000, as_of=when),
        "token_age_hours": Fact(value=72, as_of=when),
    },
)
result = decide(context, [])
```

`result.action` is `"accept"` or `"decline"`. A decline's `reason` is the checklist code, or the id of the skill that fired.

## Episodes

Real episodes land in `episodes/`, one JSON file per id. The snapshot each episode points at lands in `contexts/`. `write_episode` appends. An id that already exists raises `EpisodeExistsError`. It does not overwrite.

```python
from tracemind import list_episodes, read_episode, write_episode

path = write_episode("episodes", episode, context=context, context_directory="contexts")
for item in list_episodes("episodes"):
    print(item.id, item.decision.action)
loaded = read_episode("episodes", episode.id)
```

```bash
tracemind list episodes
tracemind read episodes <id>
```

`point_in_time_filter(items, decision_time)` drops any item whose `outcome_known_time` is missing or after `decision_time`. `decide` applies that filter to retrieved facts before a skill can match them.

Fixtures live in `tests/fixtures/`. They are marked `synthetic=True` and `mint` is `"fixture"`. They are not a cohort. `write_episode` refuses them unless `allow_synthetic=True`.

Real episodes are written only from a CoinGecko pull and Solana RPC chain events. This tree does not contain any. A screen that shows CoinGecko numbers must say "Data by Coingecko API".

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

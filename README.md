# TraceMind

Python library for point-in-time episode traces and a deterministic checklist. Import it into an agent. TraceMind does not place trades.

`decide(context, memories)` is the decision. It is deterministic given the context and the memory list. Baseline is the same call with `memories=[]`. A loaded skill is another item in that list. Hard declines are not overridable.

Thresholds, written down before any held-out run: liquidity under 15000 USD, token age under 48 hours. They are not tuned on a holdout.

A fact with no `as_of` is absent. It is not treated as current.

## Install

Python 3.11 or newer. The only runtime dependency is pydantic 2.14.4, checked on PyPI on 3 Dec 2026 (released 19 Nov 2026). The build backend is setuptools 84.2.1, still the current PyPI release that day. No other libraries.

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

Today, pass `memories=[]`. Later, pass a skill loaded from markdown. The selector is the JSON block. Prose in the file is not a rule, and a file with no structured `applies_when` is rejected.

```python
from pathlib import Path

from tracemind import load_skill

skill = load_skill(Path("examples/fixture_skill.md"))
later = decide(context, [skill])
```

The context above has no `fixture_flag`, so that skill does not fire. [examples/agent_call.py](examples/agent_call.py) is the copyable version: `decide(context, [])` first, then the same call with the loaded skill. It does not place a trade.

## Retrieve

`retrieve(query, decision_time, items)` keeps items whose `outcome_known_time` is present and at or before `decision_time`. A missing time is excluded. A later time is excluded. An equal time stays, same as `point_in_time_filter`. An empty list is a valid store.

`query` is written on the log. It does not select or rank. This package does not score, so `scores` is an empty list.

```python
from tracemind import retrieve

found = retrieve("fixture-query", when, items)
found.items
found.log.selected
found.log.excluded_reasons
```

## CLI

`python -m tracemind` uses the stdlib argument parser. `decide` with no `--memory` is the empty memory list. `retrieve` reads a JSON list.

```bash
python -m tracemind decide tests/fixtures/contexts/fixture-episode-1.json
python -m tracemind decide tests/fixtures/contexts/fixture-episode-1.json --memory examples/fixture_skill.md
python -m tracemind retrieve tests/fixtures/memory-items.json --decision-time 2025-06-01T00:00:00Z --query fixture-query
python -m tracemind list episodes
python -m tracemind read episodes <id>
```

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

## Prior

`Prior.local(path)` records a case, recalls only what was knowable at a cutoff, and replays the decision with a lookahead audit. It advises. It does not decide, and it does not place trades.

```python
from prior import Prior

prior = Prior.local("./prior.db")
```

`python examples/prior_local.py` records a synthetic case, recalls it, seeds a rule whose `known_at` is after the decision, and exits only if that replay audit fails. `python -m prior replay CASE --audit --db ./prior.db` prints an audit and exits non-zero when it fails.

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

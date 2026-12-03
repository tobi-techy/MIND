"""Call decide from an agent. TraceMind does not place the trade.

Today the agent passes memories=[]. Later it passes a skill loaded from markdown.
"""

from datetime import datetime, timezone
from pathlib import Path

from prior.checklist import Context, Fact, decide, load_skill

when = datetime(2025, 6, 1, tzinfo=timezone.utc)
context = Context(
    mint="fixture",
    synthetic=True,
    decision_time=when,
    facts={
        "mint_authority_active": Fact(value=False, as_of=when, source="fixture"),
        "freeze_authority_active": Fact(value=False, as_of=when, source="fixture"),
        "liquidity_usd": Fact(value=20_000, as_of=when, source="fixture"),
        "token_age_hours": Fact(value=72, as_of=when, source="fixture"),
        "fixture_flag": Fact(value=True, as_of=when, source="fixture"),
    },
)

baseline = decide(context, [])
skill = load_skill(Path(__file__).with_name("fixture_skill.md"))
with_memory = decide(context, [skill])

if __name__ == "__main__":
    print(baseline.model_dump(mode="json"))
    print(with_memory.model_dump(mode="json"))

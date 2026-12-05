"""The decision layer. A playbook prefers a take; it never revokes a skip rule."""

from __future__ import annotations

import unittest
from datetime import timedelta

from prior.core.models import Attribution, Outcome, RuleEffect, RuleVersion
from prior.services.policy import PROCEED, SKIP, decide
from prior.services.similar import Neighbour
from tests.prior_factory import case, rule, utc

WHEN = utc(2026, 12, 1, 9, 0, 0)
FACTS = {"top10_holders_pct": 20, "liquidity_usd": 40_000.0, "price_usd": 1.0}


def _losing_neighbour() -> Neighbour:
    """A lookalike that settled at a loss before the cutoff."""

    settled_at = WHEN - timedelta(hours=2)
    item = case("case_neighbour", WHEN - timedelta(hours=3), facts={**FACTS, "top10_holders_pct": 30})
    settled = Outcome(
        case_id="case_neighbour",
        version=1,
        settled_at=settled_at,
        settled_by="manual",
        label="loss",
        known_at=settled_at,
        attribution=Attribution(
            benchmark="SOL",
            benchmark_return_pct=1.0,
            excess_return_pct=-6.0,
            decision_return_pct=-5.0,
            decision_quality=-0.06,
        ),
        synthetic=True,
        inputs=("case_neighbour",),
    )
    return Neighbour(case=item.model_copy(update={"outcome": settled}), similarity=0.9)


def _playbook(value: float = 45.0) -> RuleVersion:
    return rule(
        "rv_playbook",
        WHEN - timedelta(minutes=10),
        ("case_evidence",),
        effect="prefer",
        op="<=",
        value=value,
        handle="P-1",
    ).model_copy(update={"kind": "playbook", "effect": RuleEffect(type="prefer")})


class DecideTests(unittest.TestCase):
    def test_a_losing_lookalike_skips_on_its_own(self) -> None:
        self.assertEqual(decide(FACTS, rules=(), neighbours=(_losing_neighbour(),), cutoff=WHEN), (SKIP, None))

    def test_a_playbook_that_fires_suppresses_the_lookalike_skip(self) -> None:
        self.assertEqual(
            decide(FACTS, rules=(_playbook(),), neighbours=(_losing_neighbour(),), cutoff=WHEN), (PROCEED, None)
        )

    def test_a_playbook_that_does_not_fire_leaves_the_lookalike_skip_standing(self) -> None:
        self.assertEqual(
            decide(
                {**FACTS, "top10_holders_pct": 80},
                rules=(_playbook(),),
                neighbours=(_losing_neighbour(),),
                cutoff=WHEN,
            ),
            (SKIP, None),
        )

    def test_a_skip_rule_still_beats_a_playbook_that_fires_beside_it(self) -> None:
        skip = rule("rv_skip", WHEN - timedelta(minutes=10), ("case_evidence",), value=60, handle="R-1")
        facts = {**FACTS, "top10_holders_pct": 80}
        self.assertEqual(decide(facts, rules=(_playbook(100.0), skip), neighbours=(), cutoff=WHEN), (SKIP, None))
        self.assertEqual(decide(facts, rules=(skip, _playbook(100.0)), neighbours=(), cutoff=WHEN), (SKIP, None))


if __name__ == "__main__":
    unittest.main()

import unittest
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError

from tracemind import decide
from tracemind.models import Clause, Context, Decision, Fact, Skill

T0 = datetime(2025, 6, 1, tzinfo=timezone.utc)


def snap(**facts: object) -> Context:
    built = {
        name: Fact(value=value, as_of=T0, source="fixture")
        for name, value in facts.items()
    }
    return Context(mint="fixture", synthetic=True, facts=built, decision_time=T0)


def clean(**overrides: object) -> Context:
    facts: dict[str, object] = {
        "mint_authority_active": False,
        "freeze_authority_active": False,
        "liquidity_usd": 20_000,
        "token_age_hours": 72,
    }
    facts.update(overrides)
    return snap(**facts)


class DecisionTests(unittest.TestCase):
    def test_mint_authority_declines(self) -> None:
        result = decide(clean(mint_authority_active=True), [])
        self.assertEqual(result, Decision(action="decline", reason="mint_authority"))

    def test_lp_removed_declines_and_is_not_overridable(self) -> None:
        ctx = clean(lp_removed=True)
        self.assertEqual(decide(ctx, []), Decision(action="decline", reason="lp_removed"))
        skill = Skill(
            id="fixture_soft_override",
            version=1,
            valid_from=T0,
            action="accept",
            applies_when=[Clause(field="lp_removed", op="eq", value=True)],
            overrides=["lp_removed", "thin_liquidity"],
        )
        self.assertEqual(decide(ctx, [skill]), Decision(action="decline", reason="lp_removed"))

    def test_freeze_authority_declines(self) -> None:
        result = decide(clean(freeze_authority_active=True), [])
        self.assertEqual(result, Decision(action="decline", reason="freeze_authority"))

    def test_mint_authority_wins_over_freeze(self) -> None:
        result = decide(clean(mint_authority_active=True, freeze_authority_active=True), [])
        self.assertEqual(result.reason, "mint_authority")

    def test_thin_liquidity_declines(self) -> None:
        result = decide(clean(liquidity_usd=14_999), [])
        self.assertEqual(result, Decision(action="decline", reason="thin_liquidity"))

    def test_liquidity_boundary_accepts(self) -> None:
        result = decide(clean(liquidity_usd=15_000), [])
        self.assertEqual(result.action, "accept")

    def test_too_new_declines(self) -> None:
        result = decide(clean(token_age_hours=47), [])
        self.assertEqual(result, Decision(action="decline", reason="too_new"))

    def test_age_boundary_accepts(self) -> None:
        result = decide(clean(token_age_hours=48), [])
        self.assertEqual(result.action, "accept")

    def test_clean_token_accepts(self) -> None:
        self.assertEqual(decide(clean(), []), Decision(action="accept", reason=None))

    def test_baseline_is_empty_memory_list(self) -> None:
        ctx = clean(liquidity_usd=1_000)
        self.assertEqual(decide(ctx), decide(ctx, []))

    def test_missing_as_of_does_not_count_as_current(self) -> None:
        facts = dict(clean().facts)
        facts["liquidity_usd"] = Fact(value=1, as_of=None, source="fixture")
        blind = Context(mint="fixture", synthetic=True, facts=facts, decision_time=T0)
        self.assertFalse(blind.has("liquidity_usd"))
        self.assertEqual(decide(blind, []).action, "accept")

    def test_as_of_after_decision_time_is_absent(self) -> None:
        facts = dict(clean().facts)
        facts["mint_authority_active"] = Fact(value=True, as_of=T0 + timedelta(days=1), source="fixture")
        leaked = Context(mint="fixture", synthetic=True, facts=facts, decision_time=T0)
        self.assertFalse(leaked.has("mint_authority_active"))
        self.assertEqual(decide(leaked, []).action, "accept")

    def test_memory_skill_decline_fires(self) -> None:
        skill = Skill(
            id="fixture_skill_decline",
            version=1,
            valid_from=T0,
            action="decline",
            applies_when=[Clause(field="fixture_flag", op="eq", value=True)],
        )
        ctx = clean(fixture_flag=True)
        self.assertEqual(decide(ctx, []).action, "accept")
        self.assertEqual(decide(ctx, [skill]), Decision(action="decline", reason="fixture_skill_decline"))

    def test_memory_decline_from_retrieved_fact_not_snapshot(self) -> None:
        skill = {
            "id": "fixture_prior_pattern",
            "version": 1,
            "valid_from": T0.isoformat(),
            "action": "decline",
            "applies_when": [{"field": "deployer_prior_rug_count", "op": "gte", "value": 1}],
        }
        fact = {
            "id": "fixture-fact-1",
            "field": "deployer_prior_rug_count",
            "value": 1,
            "as_of": T0.isoformat(),
            "outcome_known_time": (T0 - timedelta(days=1)).isoformat(),
            "pattern": "deployer_prior_rug",
        }
        ctx = clean()
        self.assertNotIn("deployer_prior_rug_count", ctx.facts)
        self.assertEqual(decide(ctx, [fact, skill]), Decision(action="decline", reason="fixture_prior_pattern"))

    def test_future_outcome_fact_does_not_fire_skill(self) -> None:
        skill = Skill(
            id="fixture_prior_pattern",
            version=1,
            valid_from=T0,
            action="decline",
            applies_when=[Clause(field="deployer_prior_rug_count", op="gte", value=1)],
        )
        fact = {
            "id": "fixture-fact-future",
            "field": "deployer_prior_rug_count",
            "value": 2,
            "as_of": (T0 - timedelta(days=2)).isoformat(),
            "outcome_known_time": (T0 + timedelta(days=1)).isoformat(),
            "pattern": "deployer_prior_rug",
        }
        self.assertEqual(decide(clean(), [fact, skill]).action, "accept")

    def test_accept_overrides_thin_liquidity_and_too_new(self) -> None:
        skill = Skill(
            id="fixture_soft_override",
            action="accept",
            version=1,
            valid_from=T0,
            applies_when=[Clause(field="lp_locked", op="eq", value=True)],
            overrides=["thin_liquidity", "too_new"],
        )
        ctx = clean(liquidity_usd=1_000, token_age_hours=1, lp_locked=True)
        self.assertEqual(decide(ctx, []).reason, "thin_liquidity")
        self.assertEqual(decide(ctx, [skill]), Decision(action="accept", reason=None))

    def test_accept_does_not_override_mint_authority(self) -> None:
        skill = Skill(
            id="fixture_soft_override",
            action="accept",
            version=1,
            valid_from=T0,
            applies_when=[Clause(field="lp_locked", op="eq", value=True)],
            overrides=["thin_liquidity", "too_new", "mint_authority"],
        )
        ctx = clean(
            mint_authority_active=True,
            liquidity_usd=1_000,
            token_age_hours=1,
            lp_locked=True,
        )
        self.assertEqual(decide(ctx, [skill]), Decision(action="decline", reason="mint_authority"))

    def test_partial_override_declines_first_remaining_soft_reason(self) -> None:
        skill = Skill(
            id="fixture_age_only",
            action="accept",
            version=1,
            valid_from=T0,
            applies_when=[Clause(field="lp_locked", op="eq", value=True)],
            overrides=["too_new"],
        )
        ctx = clean(liquidity_usd=1_000, token_age_hours=1, lp_locked=True)
        self.assertEqual(decide(ctx, [skill]).reason, "thin_liquidity")

    def test_skill_valid_from_after_decision_time_does_not_fire(self) -> None:
        later = Skill(
            id="R-14",
            version=3,
            valid_from=T0 + timedelta(days=30),
            action="decline",
            applies_when=[Clause(field="fixture_flag", op="eq", value=True)],
        )
        earlier = Skill(
            id="R-14",
            version=2,
            valid_from=T0 - timedelta(days=1),
            action="decline",
            applies_when=[Clause(field="fixture_flag", op="eq", value=True)],
        )
        ctx = clean(fixture_flag=True)
        self.assertEqual(decide(ctx, [later]).action, "accept")
        self.assertEqual(decide(ctx, [later, earlier]), Decision(action="decline", reason="R-14"))

    def test_other_mint_memory_does_not_overwrite_this_token(self) -> None:
        skill = Skill(
            id="thin_note",
            version=1,
            valid_from=T0,
            action="decline",
            applies_when=[Clause(field="liquidity_usd", op="lt", value=15_000)],
        )
        note = {
            "id": "old-liquidity-note",
            "field": "liquidity_usd",
            "value": 100,
            "as_of": (T0 - timedelta(days=1)).isoformat(),
            "outcome_known_time": (T0 - timedelta(days=1)).isoformat(),
            "mint": "other-mint",
        }
        ctx = clean(liquidity_usd=20_000)
        self.assertEqual(decide(ctx, [note, skill]).action, "accept")

    def test_missing_clause_value_does_not_match(self) -> None:
        skill = Skill(
            id="top10_rule",
            version=1,
            valid_from=T0,
            action="decline",
            applies_when=[Clause(field="top10_pct", op="gt", value=0.60)],
        )
        facts = dict(clean().facts)
        facts["top10_pct"] = Fact(value=None, as_of=T0, source="fixture")
        ctx = Context(mint="fixture", synthetic=True, facts=facts, decision_time=T0)
        self.assertEqual(decide(ctx, [skill]).action, "accept")

    def test_skill_without_selector_is_refused(self) -> None:
        with self.assertRaises(ValidationError):
            Skill(id="bare", action="decline", applies_when=[])


if __name__ == "__main__":
    unittest.main()

"""Execution cost as the runner measured it: slippage and fees. Fixtures only."""

from __future__ import annotations

import unittest

from prior.core.models import Case, Execution, Fill, Size
from prior.services.benchmark import attribute
from tests.prior_factory import case, utc

WHEN = utc(2026, 12, 3, 8, 12, 4)


def _cost(
    notional: float | None,
    *,
    fill: float | None = None,
    quote: float | None = None,
    fees: float | None = None,
) -> float | None:
    recorded = case("case_buy", WHEN, facts={"price_usd": 1.0, "sol_price_usd": 100})
    execution = Execution(
        case_id=recorded.id,
        version=1,
        status="filled",
        fills=() if fill is None or notional is None else (Fill(qty=notional / fill, price=fill, at=WHEN),),
        quote_price=quote,
        fill_price=fill,
        fees_usd=fees,
        known_at=WHEN,
        synthetic=True,
    )
    recorded = recorded.model_copy(
        update={"execution": execution, "size": None if notional is None else Size(quote_amount=notional)}
    )
    return attribute(recorded, None, entry_price=1.0, exit_price=1.0, sol_exit=None, resolution=None).execution_cost_pct


class CostTests(unittest.TestCase):
    def test_a_fill_at_its_quote_costs_its_fee(self) -> None:
        self.assertAlmostEqual(_cost(50, fill=1.00, quote=1.00, fees=0.10), 0.2)

    def test_a_fill_above_its_quote_costs_slippage_plus_fees(self) -> None:
        self.assertAlmostEqual(_cost(50, fill=1.01, quote=1.00, fees=0.10), 1.2)

    def test_slippage_alone_still_counts_when_no_fee_was_recorded(self) -> None:
        self.assertAlmostEqual(_cost(50, fill=1.01, quote=1.00), 1.0)

    def test_a_fee_alone_still_counts_when_no_quote_was_recorded(self) -> None:
        self.assertAlmostEqual(_cost(50, fees=0.10), 0.2)

    def test_fees_without_a_notional_are_none_rather_than_slippage(self) -> None:
        self.assertIsNone(_cost(None, fill=1.01, quote=1.00, fees=0.10))

    def test_no_execution_is_none(self) -> None:
        recorded = case("case_buy", WHEN, facts={"price_usd": 1.0, "sol_price_usd": 100})
        attributed = attribute(recorded, None, entry_price=1.0, exit_price=1.0, sol_exit=None, resolution=None)
        self.assertIsNone(attributed.execution_cost_pct)


def _intent(
    horizon: str = "24h",
    *,
    target: float = 20.0,
    stop: float = -10.0,
    entry: float = 1.0,
) -> Case:
    recorded = case("case_buy", WHEN, facts={"price_usd": entry, "sol_price_usd": 100})
    return Case.model_validate(
        {
            **recorded.model_dump(mode="json"),
            "intent": {"horizon": horizon, "target_pct": target, "stop_pct": stop},
        }
    )


def _met(recorded: Case, path: dict[str, float], *, entry: float = 1.0) -> bool | None:
    return attribute(
        recorded,
        None,
        entry_price=entry,
        exit_price=path.get("24h"),
        sol_exit=None,
        resolution=None,
        path=path,
    ).intent_met


class IntentTests(unittest.TestCase):
    def test_a_path_that_touched_the_target_first_met_the_intent(self) -> None:
        self.assertIs(_met(_intent(), {"1h": 1.05, "6h": 1.25, "24h": 1.10}), True)

    def test_a_path_that_touched_the_stop_first_did_not(self) -> None:
        self.assertIs(_met(_intent(), {"1h": 0.95, "6h": 0.88, "24h": 1.30}), False)

    def test_a_target_after_the_intended_horizon_does_not_count(self) -> None:
        recorded = _intent("6h")
        self.assertIs(_met(recorded, {"1h": 1.0, "6h": 1.05, "24h": 1.40}), False)

    def test_a_stop_after_the_intended_horizon_does_not_count(self) -> None:
        recorded = _intent("6h")
        self.assertIs(_met(recorded, {"1h": 1.0, "6h": 0.98, "24h": 0.80}), False)

    def test_a_case_with_no_intent_leaves_intent_met_none(self) -> None:
        recorded = case("case_buy", WHEN, facts={"price_usd": 1.0, "sol_price_usd": 100})
        self.assertIsNone(_met(recorded, {"1h": 1.0, "6h": 1.3, "24h": 1.5}))

    def test_an_intent_at_a_horizon_the_case_never_read_is_none(self) -> None:
        self.assertIsNone(_met(_intent("7d"), {"1h": 1.3, "6h": 1.4, "24h": 1.5}))

    def test_no_priced_path_is_none_rather_than_a_miss(self) -> None:
        self.assertIsNone(_met(_intent("resolution"), {}))

    def test_a_path_outside_the_stated_bands_is_a_miss_not_a_none(self) -> None:
        self.assertIs(_met(_intent(), {"1h": 1.02, "6h": 0.99, "24h": 1.01}), False)


def _buy() -> Case:
    return case("case_buy", WHEN, facts={"price_usd": 1.0, "sol_price_usd": 100})


def _skip() -> Case:
    return case("case_skip", WHEN, action="skip", facts={"price_usd": 1.0, "sol_price_usd": 100})


def _prediction() -> Case:
    recorded = case("case_pred", WHEN, action="bet_yes", facts={"implied_probability": 0.7, "price_usd": 0.7})
    return recorded.model_copy(update={"kind": "prediction", "size": Size(quote_amount=50, probability=0.7)})


def _attributed(
    recorded: Case,
    *,
    entry: float | None = 1.0,
    exit_price: float | None = 0.80,
    sol_exit: float | None = 90.0,
    resolution: str | None = None,
    outcome_known: bool = True,
):
    return attribute(
        recorded,
        None,
        entry_price=entry,
        exit_price=exit_price,
        sol_exit=sol_exit,
        resolution=resolution,
        outcome_known=outcome_known,
    )


class ExcessTests(unittest.TestCase):
    def test_a_settled_buy_is_scored_against_the_sol_benchmark(self) -> None:
        attributed = _attributed(_buy())
        self.assertAlmostEqual(attributed.benchmark_return_pct, -10.0)
        self.assertAlmostEqual(attributed.decision_return_pct, -20.0)
        self.assertAlmostEqual(attributed.excess_return_pct, -10.0)
        self.assertAlmostEqual(attributed.decision_quality, -0.1)

    def test_a_settled_skip_scores_the_benchmark_it_did_not_take(self) -> None:
        attributed = _attributed(_skip())
        self.assertAlmostEqual(attributed.benchmark_return_pct, -10.0)
        self.assertAlmostEqual(attributed.decision_return_pct, -20.0)
        self.assertAlmostEqual(attributed.excess_return_pct, 10.0)
        self.assertAlmostEqual(attributed.decision_quality, 0.1)

    def test_an_unsettled_case_carries_no_excess(self) -> None:
        attributed = _attributed(_buy(), exit_price=None, sol_exit=92.0, outcome_known=False)
        self.assertAlmostEqual(attributed.benchmark_return_pct, -8.0)
        self.assertIsNone(attributed.decision_return_pct)
        self.assertIsNone(attributed.excess_return_pct)
        self.assertIsNone(attributed.decision_quality)

    def test_an_unsettled_skip_carries_no_excess_either(self) -> None:
        attributed = _attributed(_skip(), exit_price=None, sol_exit=92.0, outcome_known=False)
        self.assertAlmostEqual(attributed.benchmark_return_pct, -8.0)
        self.assertIsNone(attributed.excess_return_pct)
        self.assertIsNone(attributed.decision_quality)

    def test_a_settled_case_whose_own_return_is_unknown_carries_no_excess(self) -> None:
        attributed = _attributed(_buy(), exit_price=None, sol_exit=92.0)
        self.assertAlmostEqual(attributed.benchmark_return_pct, -8.0)
        self.assertIsNone(attributed.excess_return_pct)
        self.assertIsNone(attributed.decision_quality)

    def test_a_settled_prediction_is_scored_against_its_implied_probability(self) -> None:
        attributed = _attributed(_prediction(), entry=None, exit_price=None, sol_exit=None, resolution="yes")
        self.assertAlmostEqual(attributed.benchmark_return_pct, 300.0 / 7.0)
        self.assertAlmostEqual(attributed.decision_return_pct, 300.0 / 7.0)
        self.assertAlmostEqual(attributed.excess_return_pct, 0.0)
        self.assertAlmostEqual(attributed.decision_quality, 0.0)


if __name__ == "__main__":
    unittest.main()

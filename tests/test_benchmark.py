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


if __name__ == "__main__":
    unittest.main()

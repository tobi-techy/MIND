import unittest
from datetime import datetime, timedelta, timezone

from prior.checklist.label import label_outcome

FIRST = datetime(2025, 3, 1, tzinfo=timezone.utc)


class LabelTests(unittest.TestCase):
    def test_unobserved_window_stays_pending(self) -> None:
        self.assertEqual(label_outcome(first_buy_at=FIRST), "pending")

    def test_lp_removal_inside_30_days_is_rug(self) -> None:
        label = label_outcome(
            first_buy_at=FIRST,
            lp_removals=[FIRST + timedelta(days=30)],
            window_observed=True,
        )
        self.assertEqual(label, "rug")

    def test_lp_removal_after_window_is_not_rug(self) -> None:
        label = label_outcome(
            first_buy_at=FIRST,
            lp_removals=[FIRST + timedelta(days=30, seconds=1)],
            window_observed=True,
        )
        self.assertEqual(label, "survivor")

    def test_mint_dump_over_80_percent_is_rug(self) -> None:
        label = label_outcome(
            first_buy_at=FIRST,
            mint_dumps=[(FIRST + timedelta(days=1), 0.81)],
            window_observed=True,
        )
        self.assertEqual(label, "rug")

    def test_mint_dump_at_80_percent_is_not_rug(self) -> None:
        label = label_outcome(
            first_buy_at=FIRST,
            mint_dumps=[(FIRST + timedelta(days=1), 0.80)],
            softer_adverse=True,
            window_observed=True,
        )
        self.assertEqual(label, "loss")

    def test_softer_adverse_is_loss_not_rug(self) -> None:
        label = label_outcome(first_buy_at=FIRST, softer_adverse=True, window_observed=True)
        self.assertEqual(label, "loss")


if __name__ == "__main__":
    unittest.main()

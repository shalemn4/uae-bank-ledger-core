"""INTENTIONAL FAILING TEST — Assessment Artifact (kept outside `tests/`).

This test is intentionally written to FAIL against the current ledger design.
Do NOT disguise it as passing, skip it, or merge it into the normal suite.

Run separately:
    python -m unittest intentional_failures/test_fee_waiver_limitation.py -v

What it reveals:
    On Day 5, the backdated debit E7 (value_date Day 2, AED 620.00) pushes
    ACC-001 negative on Days 2, 4, and 5, causing LedgerEngine.close_day(5) to
    append three immutable AED 25.00 overdraft fees (AED 75.00 total).

    On Day 6, E9 reverses E7 with value_date Day 2. In strict append-only mode
    without an automatic fee-waiver/re-rating policy, LedgerEngine leaves those
    three fee entries intact. Consequently, ACC-001 closes Day 6 at AED 390.00
    pre-interest (and earns AED 0.92 interest) instead of AED 465.00 (and
    AED 1.02 interest) — charging the customer AED 75.00 in fees caused solely
    by a debit that was later reversed.

    In production banking systems, reversing an erroneously posted debit would
    typically be paired with an explicit fee-waiver workflow (appending
    compensating FEE_REVERSAL credit entries with reason codes and audit
    metadata — never deleting the original fee records). This limitation is
    documented in AMBIGUITIES.md and REJECTED.md.
"""

from __future__ import annotations

import unittest

from ledger.money import Currency, Money
from ledger.replay import run_assessment_replay


class FeeWaiverLimitationTests(unittest.TestCase):
    def test_reversing_backdated_debit_waives_caused_overdraft_fees(self) -> None:
        # INTENTIONAL FAILURE: exposes the absence of compensating fee-reversal
        # entries when a backdated reversal (E9) eliminates the overdraft days
        # created by the original debit (E7).
        _, snapshots = run_assessment_replay()
        day6_acc1 = next(
            a for a in snapshots[-1].accounts if a.account_id == "ACC-001"
        )

        # Actual value returned by the current engine is AED 75.00 (3 fees kept).
        self.assertEqual(
            day6_acc1.total_fees_to_date,
            Money.zero(Currency.AED),
            "Engine retains AED 75.00 in assessed overdraft fees after E9 "
            "reverses E7; no automatic compensating fee-waiver policy exists.",
        )
        # Actual value returned by the current engine is AED 390.00 pre-interest.
        self.assertEqual(
            day6_acc1.closing_ledger_balance_pre_interest,
            Money.of("465.00", Currency.AED),
        )


if __name__ == "__main__":
    unittest.main()

"""End-to-end replay tests verifying Days 1-6 and all 8 acceptance criteria."""

from __future__ import annotations

import unittest
from fractions import Fraction

from ledger.events import AuthorizationStatus, EntryKind, ErrorCode, EventStatus
from ledger.money import Currency, Money
from ledger.replay import format_replay_report, run_assessment_replay


class AssessmentReplayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine, self.snapshots = run_assessment_replay()
        self.by_day = {snap.day: snap for snap in self.snapshots}

    def _account(self, day: int, account_id: str):
        return next(a for a in self.by_day[day].accounts if a.account_id == account_id)

    def test_day_by_day_closing_balances_and_holds(self) -> None:
        self.assertEqual(self._account(1, "ACC-001").closing_ledger_balance, Money.of("250.00", Currency.AED))
        self.assertEqual(self._account(2, "ACC-001").closing_ledger_balance, Money.of("250.00", Currency.AED))
        self.assertEqual(self._account(2, "ACC-001").available_balance, Money.of("50.00", Currency.AED))
        self.assertEqual(self._account(3, "ACC-001").closing_ledger_balance, Money.of("650.00", Currency.AED))
        self.assertEqual(self._account(3, "ACC-001").available_balance, Money.of("450.00", Currency.AED))
        self.assertEqual(self._account(4, "ACC-001").closing_ledger_balance, Money.of("465.00", Currency.AED))
        self.assertEqual(self._account(4, "ACC-001").active_holds_total, Money.zero(Currency.AED))
        self.assertEqual(self._account(5, "ACC-001").closing_ledger_balance, Money.of("-230.00", Currency.AED))
        self.assertEqual(
            self._account(6, "ACC-001").closing_ledger_balance_pre_interest,
            Money.of("390.00", Currency.AED),
        )
        self.assertEqual(
            self._account(6, "ACC-001").closing_ledger_balance,
            Money.of("390.92", Currency.AED),
        )
        self.assertEqual(self._account(5, "ACC-002").closing_ledger_balance, Money.of("10.000", Currency.BHD))
        self.assertEqual(self._account(6, "ACC-002").closing_ledger_balance, Money.of("10.008", Currency.BHD))

        # Historical available balance queries after Day 6 must reflect Auth-A's Day 2-3 hold.
        self.assertEqual(
            self.engine.active_holds_total("ACC-001", as_of_value_date=2),
            Money.of("200.00", Currency.AED),
        )
        self.assertEqual(
            self.engine.available_balance("ACC-001", as_of_value_date=2),
            Money.of("25.00", Currency.AED),
        )
        self.assertEqual(
            self.engine.available_balance("ACC-001", as_of_value_date=4),
            Money.of("415.00", Currency.AED),
        )

    def test_criterion_1_day_2_pre_fee_balance_at_end_of_day_5_is_minus_370(self) -> None:
        # Compute Day 2 balance excluding OVERDRAFT_FEE entries while E7 is active.
        pre_fee_entries = [
            e
            for e in self.engine.entries
            if e.account_id == "ACC-001"
            and e.processing_day <= 5
            and e.value_date <= 2
            and e.kind is not EntryKind.OVERDRAFT_FEE
        ]
        balance = sum((e.signed_amount for e in pre_fee_entries), Money.zero(Currency.AED))
        self.assertEqual(balance, Money.of("-370.00", Currency.AED))

    def test_criterion_2_rejected_e7_causes_three_fees_not_one(self) -> None:
        fees = [
            e
            for e in self.engine.entries
            if e.account_id == "ACC-001" and e.kind is EntryKind.OVERDRAFT_FEE
        ]
        self.assertEqual([f.value_date for f in fees], [2, 4, 5])
        self.assertTrue(all(f.processing_day == 5 for f in fees))
        self.assertEqual(
            sum((f.signed_amount for f in fees), Money.zero(Currency.AED)),
            Money.of("-75.00", Currency.AED),
        )
        self.assertEqual(
            dict(self._account(5, "ACC-001").historical_closing_balances)[3],
            Money.of("5.00", Currency.AED),
        )

    def test_criterion_3_auth_a_settlement_accepted(self) -> None:
        e5 = next(o for o in self.engine.outcomes if o.event.event_id == "E5")
        self.assertEqual(e5.status, EventStatus.ACCEPTED)
        view = self.engine.authorization_view("Auth-A")
        assert view is not None
        self.assertEqual(view.status, AuthorizationStatus.SETTLED)
        self.assertEqual(view.hold_amount, Money.of("200.00", Currency.AED))
        self.assertEqual(view.settled_amount, Money.of("185.00", Currency.AED))

    def test_criterion_4_unknown_auth_z_rejected_without_debit(self) -> None:
        e6 = next(o for o in self.engine.outcomes if o.event.event_id == "E6")
        self.assertEqual(e6.status, EventStatus.REJECTED)
        self.assertEqual(e6.entry_ids, ())
        assert e6.error is not None
        self.assertEqual(e6.error.code, ErrorCode.UNKNOWN_AUTHORIZATION)
        self.assertFalse(any(e.source_event_id == "E6" for e in self.engine.entries))

    def test_criterion_5_auth_b_declined_due_to_negative_available_balance(self) -> None:
        e8 = next(o for o in self.engine.outcomes if o.event.event_id == "E8")
        self.assertEqual(e8.status, EventStatus.REJECTED)
        assert e8.error is not None
        self.assertEqual(e8.error.code, ErrorCode.INSUFFICIENT_AVAILABLE_BALANCE)
        self.assertIsNone(self.engine.authorization_view("Auth-B"))

    def test_criterion_6_rejected_e9_does_not_restore_pre_e7_fees_or_balances(self) -> None:
        self.assertTrue(any(e.source_event_id == "E7" for e in self.engine.entries))
        self.assertTrue(any(e.source_event_id == "E9" for e in self.engine.entries))
        acc1_day6 = self._account(6, "ACC-001")
        self.assertEqual(acc1_day6.total_fees_to_date, Money.of("75.00", Currency.AED))
        self.assertEqual(acc1_day6.closing_ledger_balance_pre_interest, Money.of("390.00", Currency.AED))
        self.assertNotEqual(acc1_day6.closing_ledger_balance_pre_interest, Money.of("465.00", Currency.AED))

    def test_criterion_7_rejected_bhd_instalments_sum_exactly_to_10_000(self) -> None:
        e10_entries = [e for e in self.engine.entries if e.source_event_id == "E10"]
        self.assertEqual(
            [e.signed_amount for e in e10_entries],
            [
                Money.of("3.334", Currency.BHD),
                Money.of("3.333", Currency.BHD),
                Money.of("3.333", Currency.BHD),
            ],
        )
        self.assertEqual(
            sum((e.signed_amount for e in e10_entries), Money.zero(Currency.BHD)),
            Money.of("10.000", Currency.BHD),
        )

    def test_criterion_8_rejected_daily_interest_sums_exactly_to_capitalized_total(self) -> None:
        acc1_day6 = self._account(6, "ACC-001")
        schedule = acc1_day6.interest_schedule
        self.assertEqual(
            [item.allocated_amount for item in schedule],
            [
                Money.of("0.10", Currency.AED),
                Money.of("0.09", Currency.AED),
                Money.of("0.25", Currency.AED),
                Money.of("0.17", Currency.AED),
                Money.of("0.16", Currency.AED),
                Money.of("0.15", Currency.AED),
            ],
        )
        sum_allocated = sum((item.allocated_amount for item in schedule), Money.zero(Currency.AED))
        self.assertEqual(sum_allocated, acc1_day6.interest_capitalized_today)
        self.assertEqual(acc1_day6.interest_capitalized_today, Money.of("0.92", Currency.AED))
        # Confirm exact rational total is 0.9180 AED (91.8 fils).
        self.assertEqual(sum((item.exact_minor for item in schedule), Fraction(0)), Fraction(918, 10))

        acc2_day6 = self._account(6, "ACC-002")
        self.assertEqual(acc2_day6.interest_capitalized_today, Money.of("0.008", Currency.BHD))

    def test_replay_is_deterministic_and_report_renders_all_six_days(self) -> None:
        engine2, snapshots2 = run_assessment_replay()
        self.assertEqual(self.engine.entries, engine2.entries)
        self.assertEqual(self.engine.errors, engine2.errors)
        self.assertEqual(self.snapshots, snapshots2)
        report = format_replay_report(self.engine, self.snapshots)
        for day in range(1, 7):
            self.assertIn(f"DAY {day}", report)
        self.assertIn("UNKNOWN_AUTHORIZATION", report)
        self.assertIn("INSUFFICIENT_AVAILABLE_BALANCE", report)


if __name__ == "__main__":
    unittest.main()

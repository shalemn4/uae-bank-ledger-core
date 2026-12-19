"""Unit tests for core ledger rules, edge cases, and invariants."""

from __future__ import annotations

import unittest
from dataclasses import FrozenInstanceError

from ledger.engine import LedgerEngine
from ledger.events import (
    AccountConfig,
    AuthorizationStatus,
    EntryKind,
    ErrorCode,
    EventStatus,
    EventType,
    LedgerEvent,
)
from ledger.money import Currency, Money


def _make_engine() -> LedgerEngine:
    engine = LedgerEngine()
    engine.open_account(AccountConfig("ACC-001", Currency.AED, Money.zero(Currency.AED)))
    engine.open_account(AccountConfig("ACC-002", Currency.BHD, Money.zero(Currency.BHD)))
    return engine


class LedgerRulesTests(unittest.TestCase):
    def test_hold_reduces_available_balance_not_ledger_balance(self) -> None:
        engine = _make_engine()
        engine.apply_event(
            LedgerEvent("E1", 1, 1, EventType.CREDIT, "ACC-001", Money.of("250.00", Currency.AED))
        )
        outcome = engine.apply_event(
            LedgerEvent(
                "E2",
                1,
                1,
                EventType.AUTHORIZATION,
                "ACC-001",
                Money.of("200.00", Currency.AED),
                auth_id="A1",
            )
        )
        self.assertEqual(outcome.status, EventStatus.ACCEPTED)
        self.assertEqual(engine.ledger_balance("ACC-001"), Money.of("250.00", Currency.AED))
        self.assertEqual(engine.active_holds_total("ACC-001"), Money.of("200.00", Currency.AED))
        self.assertEqual(engine.available_balance("ACC-001"), Money.of("50.00", Currency.AED))

    def test_authorization_at_exact_zero_available_boundary_is_approved(self) -> None:
        engine = _make_engine()
        engine.apply_event(
            LedgerEvent("E1", 1, 1, EventType.CREDIT, "ACC-001", Money.of("100.00", Currency.AED))
        )
        outcome = engine.apply_event(
            LedgerEvent(
                "E2",
                1,
                1,
                EventType.AUTHORIZATION,
                "ACC-001",
                Money.of("100.00", Currency.AED),
                auth_id="A-exact",
            )
        )
        self.assertEqual(outcome.status, EventStatus.ACCEPTED)
        self.assertEqual(engine.available_balance("ACC-001"), Money.zero(Currency.AED))

    def test_authorization_one_fil_over_available_is_declined(self) -> None:
        engine = _make_engine()
        engine.apply_event(
            LedgerEvent("E1", 1, 1, EventType.CREDIT, "ACC-001", Money.of("100.00", Currency.AED))
        )
        outcome = engine.apply_event(
            LedgerEvent(
                "E2",
                1,
                1,
                EventType.AUTHORIZATION,
                "ACC-001",
                Money.of("100.01", Currency.AED),
                auth_id="A-over",
            )
        )
        self.assertEqual(outcome.status, EventStatus.REJECTED)
        assert outcome.error is not None
        self.assertEqual(outcome.error.code, ErrorCode.INSUFFICIENT_AVAILABLE_BALANCE)
        self.assertIsNone(engine.authorization_view("A-over"))

    def test_partial_settlement_releases_full_hold_and_credits_excess_availability(self) -> None:
        engine = _make_engine()
        engine.apply_event(
            LedgerEvent("E1", 1, 1, EventType.CREDIT, "ACC-001", Money.of("200.00", Currency.AED))
        )
        engine.apply_event(
            LedgerEvent(
                "E2",
                1,
                1,
                EventType.AUTHORIZATION,
                "ACC-001",
                Money.of("150.00", Currency.AED),
                auth_id="A1",
            )
        )
        outcome = engine.apply_event(
            LedgerEvent(
                "E3",
                2,
                2,
                EventType.SETTLEMENT,
                "ACC-001",
                Money.of("120.00", Currency.AED),
                auth_id="A1",
            )
        )
        self.assertEqual(outcome.status, EventStatus.ACCEPTED)
        self.assertEqual(engine.ledger_balance("ACC-001"), Money.of("80.00", Currency.AED))
        self.assertEqual(engine.active_holds_total("ACC-001"), Money.zero(Currency.AED))
        self.assertEqual(engine.available_balance("ACC-001"), Money.of("80.00", Currency.AED))
        view = engine.authorization_view("A1")
        assert view is not None
        self.assertEqual(view.status, AuthorizationStatus.SETTLED)
        self.assertEqual(view.settled_amount, Money.of("120.00", Currency.AED))

    def test_settlement_errors_and_lifecycle_release(self) -> None:
        engine = _make_engine()
        engine.apply_event(
            LedgerEvent("E1", 1, 1, EventType.CREDIT, "ACC-001", Money.of("500.00", Currency.AED))
        )
        engine.apply_event(
            LedgerEvent(
                "E2",
                1,
                1,
                EventType.AUTHORIZATION,
                "ACC-001",
                Money.of("100.00", Currency.AED),
                auth_id="A1",
            )
        )
        over = engine.apply_event(
            LedgerEvent(
                "E3",
                1,
                1,
                EventType.SETTLEMENT,
                "ACC-001",
                Money.of("100.01", Currency.AED),
                auth_id="A1",
            )
        )
        self.assertEqual(over.status, EventStatus.REJECTED)
        assert over.error is not None
        self.assertEqual(over.error.code, ErrorCode.SETTLEMENT_EXCEEDS_HOLD)

        wrong_acct = engine.apply_event(
            LedgerEvent(
                "E4",
                1,
                1,
                EventType.SETTLEMENT,
                "ACC-002",
                Money.of("50.000", Currency.BHD),
                auth_id="A1",
            )
        )
        self.assertEqual(wrong_acct.status, EventStatus.REJECTED)
        assert wrong_acct.error is not None
        self.assertEqual(wrong_acct.error.code, ErrorCode.AUTHORIZATION_ACCOUNT_MISMATCH)

        unknown = engine.apply_event(
            LedgerEvent(
                "E5",
                1,
                1,
                EventType.SETTLEMENT,
                "ACC-001",
                Money.of("10.00", Currency.AED),
                auth_id="NOPE",
            )
        )
        self.assertEqual(unknown.status, EventStatus.REJECTED)
        assert unknown.error is not None
        self.assertEqual(unknown.error.code, ErrorCode.UNKNOWN_AUTHORIZATION)

        expired = engine.expire_authorization("A1", processing_day=2, value_date=2)
        self.assertEqual(expired.status, AuthorizationStatus.EXPIRED)
        self.assertEqual(engine.active_holds_total("ACC-001"), Money.zero(Currency.AED))

        after_expire = engine.apply_event(
            LedgerEvent(
                "E6",
                2,
                2,
                EventType.SETTLEMENT,
                "ACC-001",
                Money.of("50.00", Currency.AED),
                auth_id="A1",
            )
        )
        self.assertEqual(after_expire.status, EventStatus.REJECTED)
        assert after_expire.error is not None
        self.assertEqual(after_expire.error.code, ErrorCode.AUTHORIZATION_NOT_ACTIVE)

        engine.apply_event(
            LedgerEvent(
                "E7",
                2,
                2,
                EventType.AUTHORIZATION,
                "ACC-001",
                Money.of("75.00", Currency.AED),
                auth_id="A2",
            )
        )
        cancelled = engine.cancel_authorization("A2", processing_day=2, value_date=2)
        self.assertEqual(cancelled.status, AuthorizationStatus.CANCELLED)
        self.assertEqual(engine.active_holds_total("ACC-001"), Money.zero(Currency.AED))

    def test_append_only_records_are_frozen_and_double_reversal_rejected(self) -> None:
        engine = _make_engine()
        engine.apply_event(
            LedgerEvent("E1", 1, 1, EventType.CREDIT, "ACC-002", Money.of("10.000", Currency.BHD), instalments=3)
        )
        first_entry = engine.entries[0]
        with self.assertRaises(FrozenInstanceError):
            first_entry.signed_amount = Money.zero(Currency.BHD)  # type: ignore[misc]

        rev1 = engine.apply_event(
            LedgerEvent("E2", 1, 1, EventType.REVERSAL, "ACC-002", target_event_id="E1")
        )
        self.assertEqual(rev1.status, EventStatus.ACCEPTED)
        self.assertEqual(len(rev1.entry_ids), 3)
        self.assertEqual(engine.ledger_balance("ACC-002"), Money.zero(Currency.BHD))
        self.assertEqual(len(engine.entries), 6)

        rev2 = engine.apply_event(
            LedgerEvent("E3", 1, 1, EventType.REVERSAL, "ACC-002", target_event_id="E1")
        )
        self.assertEqual(rev2.status, EventStatus.REJECTED)
        assert rev2.error is not None
        self.assertEqual(rev2.error.code, ErrorCode.ALREADY_REVERSED)

    def test_event_validation_rejects_bad_dates_duplicates_and_currency_mismatch(self) -> None:
        engine = _make_engine()
        future_vd = engine.apply_event(
            LedgerEvent("E1", 1, 2, EventType.CREDIT, "ACC-001", Money.of("10.00", Currency.AED))
        )
        self.assertEqual(future_vd.error.code, ErrorCode.INVALID_VALUE_DATE)  # type: ignore[union-attr]

        dup_source = engine.apply_event(
            LedgerEvent("E2", 1, 1, EventType.CREDIT, "ACC-001", Money.of("10.00", Currency.AED))
        )
        self.assertEqual(dup_source.status, EventStatus.ACCEPTED)
        dup = engine.apply_event(
            LedgerEvent("E2", 1, 1, EventType.CREDIT, "ACC-001", Money.of("10.00", Currency.AED))
        )
        self.assertEqual(dup.error.code, ErrorCode.DUPLICATE_EVENT_ID)  # type: ignore[union-attr]

        wrong_ccy = engine.apply_event(
            LedgerEvent("E3", 1, 1, EventType.CREDIT, "ACC-001", Money.of("10.000", Currency.BHD))
        )
        self.assertEqual(wrong_ccy.error.code, ErrorCode.CURRENCY_MISMATCH)  # type: ignore[union-attr]

        unknown_acct = engine.apply_event(
            LedgerEvent("E4", 1, 1, EventType.CREDIT, "ACC-999", Money.of("10.00", Currency.AED))
        )
        self.assertEqual(unknown_acct.error.code, ErrorCode.UNKNOWN_ACCOUNT)  # type: ignore[union-attr]

        zero_amt = engine.apply_event(
            LedgerEvent("E5", 1, 1, EventType.CREDIT, "ACC-001", Money.zero(Currency.AED))
        )
        self.assertEqual(zero_amt.error.code, ErrorCode.NON_POSITIVE_AMOUNT)  # type: ignore[union-attr]

        engine.close_day(1)
        closed_day = engine.apply_event(
            LedgerEvent("E6", 1, 1, EventType.CREDIT, "ACC-001", Money.of("10.00", Currency.AED))
        )
        self.assertEqual(closed_day.error.code, ErrorCode.INVALID_PROCESSING_DAY)  # type: ignore[union-attr]

    def test_backdated_fee_cascade_and_no_double_charging(self) -> None:
        engine = _make_engine()
        engine.apply_event(
            LedgerEvent("E1", 1, 1, EventType.CREDIT, "ACC-001", Money.of("10.00", Currency.AED))
        )
        engine.close_day(1)
        engine.apply_event(
            LedgerEvent("E2", 2, 1, EventType.DEBIT, "ACC-001", Money.of("20.00", Currency.AED))
        )
        snap2 = engine.close_day(2)
        fees = [e for e in engine.entries if e.kind is EntryKind.OVERDRAFT_FEE]
        self.assertEqual(len(fees), 2)
        self.assertEqual([f.value_date for f in fees], [1, 2])
        self.assertEqual(snap2.accounts[0].closing_ledger_balance, Money.of("-60.00", Currency.AED))

        engine.close_day(3)
        fees_after_day3 = [e for e in engine.entries if e.kind is EntryKind.OVERDRAFT_FEE]
        self.assertEqual([f.value_date for f in fees_after_day3], [1, 2, 3])

    def test_release_authorization_enforces_monotonic_and_open_processing_day(self) -> None:
        engine = _make_engine()
        engine.apply_event(
            LedgerEvent("E1", 2, 2, EventType.CREDIT, "ACC-001", Money.of("200.00", Currency.AED))
        )
        engine.apply_event(
            LedgerEvent(
                "E2",
                2,
                2,
                EventType.AUTHORIZATION,
                "ACC-001",
                Money.of("50.00", Currency.AED),
                auth_id="H1",
            )
        )
        engine.apply_event(
            LedgerEvent(
                "E3",
                2,
                2,
                EventType.AUTHORIZATION,
                "ACC-001",
                Money.of("40.00", Currency.AED),
                auth_id="H2",
            )
        )
        engine.close_day(2)

        with self.assertRaises(ValueError):
            engine.expire_authorization("H1", processing_day=1, value_date=1)
        with self.assertRaises(ValueError):
            engine.expire_authorization("H1", processing_day=2, value_date=2)
        with self.assertRaises(ValueError):
            engine.cancel_authorization("H2", processing_day=2, value_date=2)

        expired = engine.expire_authorization("H1", processing_day=3, value_date=3)
        self.assertEqual(expired.status, AuthorizationStatus.EXPIRED)
        self.assertEqual(engine.active_holds_total("ACC-001"), Money.of("40.00", Currency.AED))

        # Advancing to Day 3 must also block earlier processing_day=2 on H2.
        with self.assertRaises(ValueError):
            engine.cancel_authorization("H2", processing_day=2, value_date=2)
        cancelled = engine.cancel_authorization("H2", processing_day=3, value_date=3)
        self.assertEqual(cancelled.status, AuthorizationStatus.CANCELLED)

    def test_historical_available_balance_uses_holds_as_of_value_date(self) -> None:
        engine = _make_engine()
        engine.apply_event(
            LedgerEvent("E1", 1, 1, EventType.CREDIT, "ACC-001", Money.of("300.00", Currency.AED))
        )
        engine.apply_event(
            LedgerEvent(
                "E2",
                2,
                2,
                EventType.AUTHORIZATION,
                "ACC-001",
                Money.of("120.00", Currency.AED),
                auth_id="H1",
            )
        )
        engine.apply_event(
            LedgerEvent(
                "E3",
                3,
                3,
                EventType.AUTHORIZATION,
                "ACC-001",
                Money.of("80.00", Currency.AED),
                auth_id="H2",
            )
        )
        engine.apply_event(
            LedgerEvent(
                "E4",
                4,
                4,
                EventType.SETTLEMENT,
                "ACC-001",
                Money.of("100.00", Currency.AED),
                auth_id="H1",
            )
        )
        engine.cancel_authorization("H2", processing_day=5, value_date=5)

        self.assertEqual(engine.available_balance("ACC-001", as_of_value_date=1), Money.of("300.00", Currency.AED))
        self.assertEqual(engine.active_holds_total("ACC-001", as_of_value_date=2), Money.of("120.00", Currency.AED))
        self.assertEqual(engine.available_balance("ACC-001", as_of_value_date=2), Money.of("180.00", Currency.AED))
        self.assertEqual(engine.active_holds_total("ACC-001", as_of_value_date=3), Money.of("200.00", Currency.AED))
        self.assertEqual(engine.available_balance("ACC-001", as_of_value_date=3), Money.of("100.00", Currency.AED))
        self.assertEqual(engine.active_holds_total("ACC-001", as_of_value_date=4), Money.of("80.00", Currency.AED))
        self.assertEqual(engine.available_balance("ACC-001", as_of_value_date=4), Money.of("120.00", Currency.AED))
        self.assertEqual(engine.active_holds_total("ACC-001", as_of_value_date=5), Money.zero(Currency.AED))
        self.assertEqual(engine.available_balance("ACC-001"), Money.of("200.00", Currency.AED))

    def test_unused_account_already_exists_error_code_removed(self) -> None:
        self.assertNotIn("ACCOUNT_ALREADY_EXISTS", ErrorCode.__members__)


if __name__ == "__main__":
    unittest.main()

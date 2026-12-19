"""Six-day assessment scenario definition, replay runner, and report formatter."""

from __future__ import annotations

from decimal import Decimal

from ledger.engine import LedgerEngine
from ledger.events import AccountConfig, DaySnapshot, EventType, LedgerEvent
from ledger.money import Currency, Money


def build_assessment_accounts() -> tuple[AccountConfig, ...]:
    return (
        AccountConfig("ACC-001", Currency.AED, Money.zero(Currency.AED)),
        AccountConfig("ACC-002", Currency.BHD, Money.zero(Currency.BHD)),
    )


def build_assessment_events() -> tuple[LedgerEvent, ...]:
    """Return events E1 through E10 in the exact processing order specified."""
    return (
        LedgerEvent(
            event_id="E1",
            processing_day=1,
            value_date=1,
            event_type=EventType.CREDIT,
            account_id="ACC-001",
            amount=Money.of("1200.00", Currency.AED),
            description="Credit ACC-001",
        ),
        LedgerEvent(
            event_id="E2",
            processing_day=1,
            value_date=1,
            event_type=EventType.DEBIT,
            account_id="ACC-001",
            amount=Money.of("950.00", Currency.AED),
            description="Debit ACC-001",
        ),
        LedgerEvent(
            event_id="E3",
            processing_day=2,
            value_date=2,
            event_type=EventType.AUTHORIZATION,
            account_id="ACC-001",
            amount=Money.of("200.00", Currency.AED),
            auth_id="Auth-A",
            description="Hold for Auth-A",
        ),
        LedgerEvent(
            event_id="E4",
            processing_day=3,
            value_date=3,
            event_type=EventType.CREDIT,
            account_id="ACC-001",
            amount=Money.of("400.00", Currency.AED),
            description="Credit ACC-001",
        ),
        LedgerEvent(
            event_id="E5",
            processing_day=4,
            value_date=4,
            event_type=EventType.SETTLEMENT,
            account_id="ACC-001",
            amount=Money.of("185.00", Currency.AED),
            auth_id="Auth-A",
            description="Settlement for Auth-A",
        ),
        LedgerEvent(
            event_id="E6",
            processing_day=4,
            value_date=4,
            event_type=EventType.SETTLEMENT,
            account_id="ACC-001",
            amount=Money.of("180.00", Currency.AED),
            auth_id="Auth-Z",
            description="Settlement for Auth-Z (no preceding authorization)",
        ),
        LedgerEvent(
            event_id="E7",
            processing_day=5,
            value_date=2,
            event_type=EventType.DEBIT,
            account_id="ACC-001",
            amount=Money.of("620.00", Currency.AED),
            description="Backdated debit (value date Day 2)",
        ),
        LedgerEvent(
            event_id="E8",
            processing_day=5,
            value_date=5,
            event_type=EventType.AUTHORIZATION,
            account_id="ACC-001",
            amount=Money.of("90.00", Currency.AED),
            auth_id="Auth-B",
            description="Hold for Auth-B",
        ),
        LedgerEvent(
            event_id="E9",
            processing_day=6,
            value_date=2,
            event_type=EventType.REVERSAL,
            account_id="ACC-001",
            target_event_id="E7",
            description="Reversal of E7 (value date Day 2)",
        ),
        LedgerEvent(
            event_id="E10",
            processing_day=5,
            value_date=5,
            event_type=EventType.CREDIT,
            account_id="ACC-002",
            amount=Money.of("10.000", Currency.BHD),
            instalments=3,
            description="Three equal instalments",
        ),
    )


def run_assessment_replay(
    total_days: int = 6,
) -> tuple[LedgerEngine, tuple[DaySnapshot, ...]]:
    """Replay E1-E10 across Days 1-6, preserving the exact specified event order."""
    engine = LedgerEngine()
    for account in build_assessment_accounts():
        engine.open_account(account)

    events_by_day: dict[int, list[LedgerEvent]] = {d: [] for d in range(1, total_days + 1)}
    for event in build_assessment_events():
        events_by_day[event.processing_day].append(event)

    snapshots: list[DaySnapshot] = []
    for day in range(1, total_days + 1):
        for event in events_by_day[day]:
            engine.apply_event(event)
        snapshots.append(engine.close_day(day))

    return engine, tuple(snapshots)


def format_replay_report(
    engine: LedgerEngine, snapshots: tuple[DaySnapshot, ...]
) -> str:
    """Format a readable day-by-day report of balances, fees, authorizations, and errors."""
    lines: list[str] = [
        "In-Memory Account Ledger Core — Six-Day Replay Report",
        "=" * 64,
        f"Events processed: {len(engine.events)} | Ledger entries booked: {len(engine.entries)}",
        f"Overdraft fee rule: AED 25.00/day (negative closing balance, vd <= day)",
        f"Daily interest rate: 0.04% (positive closing balances only, capitalized end of Day 6)",
    ]

    for snapshot in snapshots:
        lines.append("")
        lines.append(f"DAY {snapshot.day}")
        lines.append("-" * 64)

        lines.append("Events processed:")
        for outcome in snapshot.outcomes_processed:
            evt = outcome.event
            amt = f" {evt.amount}" if evt.amount is not None else ""
            target = f" target={evt.target_event_id}" if evt.target_event_id else ""
            auth = f" auth={evt.auth_id}" if evt.auth_id else ""
            inst = f" x{evt.instalments}" if evt.instalments > 1 else ""
            lines.append(
                f"  - {evt.event_id} [{evt.event_type.value}] {evt.account_id}{amt}{inst}"
                f"{auth}{target} (vd Day {evt.value_date}) -> {outcome.status.value}"
            )

        for acc in snapshot.accounts:
            lines.append(f"Account {acc.account_id} ({acc.currency.code}):")
            if acc.interest_capitalized_today is not None:
                lines.append(
                    f"  Closing ledger balance (pre-interest): {acc.closing_ledger_balance_pre_interest}"
                )
                lines.append(
                    f"  Interest capitalized (Day 6):          {acc.interest_capitalized_today}"
                )
                lines.append(
                    f"  Closing ledger balance (final):        {acc.closing_ledger_balance}"
                )
            else:
                lines.append(f"  Closing ledger balance: {acc.closing_ledger_balance}")
            lines.append(
                f"  Active holds:           {acc.active_holds_total} | "
                f"Available balance: {acc.available_balance}"
            )

            if acc.fees_assessed_today:
                lines.append("  Fee assessments today:")
                for fee in acc.fees_assessed_today:
                    lines.append(
                        f"    - {fee.entry_id}: {fee.signed_amount} "
                        f"(value_date Day {fee.value_date}, processed Day {fee.processing_day})"
                    )
            else:
                lines.append("  Fee assessments today:  none")
            lines.append(f"  Cumulative fees booked: {acc.total_fees_to_date}")

            if acc.authorizations:
                lines.append("  Authorization states:")
                for view in acc.authorizations:
                    settled = (
                        f", settled={view.settled_amount}"
                        if view.settled_amount is not None
                        else ""
                    )
                    lines.append(
                        f"    - {view.auth_id}: {view.status.value} "
                        f"(hold={view.hold_amount}{settled}, created Day {view.created_day})"
                    )
            else:
                lines.append("  Authorization states:   none")

            if snapshot.day >= 5 and acc.account_id == "ACC-001":
                restated = ", ".join(
                    f"D{d}: {bal.format_amount()}"
                    for d, bal in acc.historical_closing_balances
                )
                lines.append(f"  Value-date balance history (as of Day {snapshot.day}): {restated}")

            if acc.interest_capitalized_today is not None:
                lines.append("  Interest accrual schedule (Days 1-6, largest-remainder allocation):")
                for item in acc.interest_schedule:
                    exact_major = Decimal(item.exact_minor.numerator) / (
                        Decimal(item.exact_minor.denominator) * acc.currency.scale
                    )
                    lines.append(
                        f"    - Day {item.day}: balance={item.closing_balance.format_amount():>8} | "
                        f"exact={exact_major:.6f} | allocated={item.allocated_amount}"
                    )

        if snapshot.errors_today:
            lines.append("Errors:")
            for err in snapshot.errors_today:
                lines.append(f"  - [{err.code.value}] {err.event_id}: {err.message}")
        else:
            lines.append("Errors: none")

    lines.append("")
    lines.append("E10 Instalment Entries (ACC-002):")
    for entry in engine.entries:
        if entry.source_event_id == "E10":
            lines.append(
                f"  - {entry.entry_id}: {entry.signed_amount} "
                f"({entry.instalment_index}/{entry.instalment_count}, vd Day {entry.value_date})"
            )

    return "\n".join(lines)

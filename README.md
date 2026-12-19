# In-Memory Account Ledger Core

A deterministic, append-only in-memory account ledger engine written in **Python 3.14 (stdlib only)** with zero external dependencies, no persistence, no web layer, and no UI.

It models two multi-currency accounts (`ACC-001` in AED, `ACC-002` in BHD), replays events `E1`–`E10` across Days 1–6, separates event processing days from financial value dates, tracks authorization holds independently of ledger balances, assesses overdraft fees idempotently across backdated value dates, and capitalizes daily interest at end of Day 6 with exact rounding allocation.

## Requirements

- Python 3.10+ (developed and verified on Python 3.14.3).
- No third-party packages.

## Quick start

Run the full six-day replay report:

```bash
python run_replay.py
```

Run the normal passing test suite (33 tests):

```bash
python -m unittest discover -s tests -v
```

Run the **intentional failing test** separately (expected exit code `1`):

```bash
python -m unittest intentional_failures/test_fee_waiver_limitation.py -v
```

`intentional_failures/` is intentionally placed outside `tests/` so it cannot disguise itself as passing or make the healthy suite look broken. See its inline docstring, `AMBIGUITIES.md`, and `REJECTED.md` for details.

## Repository layout

```text
ledger/
  money.py     # Currency exponents, Money (int minor units), split_equal, rounding helpers
  events.py    # Frozen dataclasses and enums for events, entries, holds, errors, snapshots
  engine.py    # LedgerEngine: append-only store, validation, fee sweep, interest, snapshots
  replay.py    # Assessment accounts/events (E1-E10), 6-day runner, report formatter
run_replay.py  # CLI entry point printing Day 1-Day 6 replay output
tests/
  test_money.py   # Exact arithmetic, float rejection, instalment split, rounding allocation
  test_ledger.py  # Ledger rules, authorization lifecycle, validation, backdated cascades
  test_replay.py  # End-to-end Day 1-Day 6 replay and all 8 acceptance criteria
intentional_failures/
  test_fee_waiver_limitation.py  # Intentional failing artifact exposing missing fee-waiver policy
README.md
NUMBERS.md
AMBIGUITIES.md
REJECTED.md
WORKLOG.md
```

## Reading the daily replay output

Each `DAY N` section prints:

1. **Events processed** — event ID, type, account, amount, value date (`vd Day X`), and `ACCEPTED` or `REJECTED`.
2. **Account state** —
   - `Closing ledger balance`: opening balance plus all booked entries with `value_date <= N`. On Day 6, both pre-interest and post-capitalization balances are printed.
   - `Active holds` and `Available balance`: `available = ledger - active_holds`. Holds never alter ledger balance.
   - `Fee assessments today` and `Cumulative fees booked`: shows the exact `value_date` and `processing_day` of each overdraft fee entry.
   - `Authorization states`: derived status (`ACTIVE`, `SETTLED`, `EXPIRED`, `CANCELLED`) reconstructed from append-only `AuthorizationTransition` records. Rejected authorization requests (like `E8`/`Auth-B`) do not enter the hold ledger and appear under `Events processed` and `Errors`.
   - `Value-date balance history (as of Day N)` (Days 5–6, `ACC-001`): shows how late-arriving backdated entries (`E7`, `E9`) restate prior value-date balances without mutating historical entries.
   - `Interest accrual schedule` (Day 6): exact rational accrual vs. largest-remainder allocated daily accrual for every day, summing exactly to the single capitalized credit entry.
3. **Errors** — structured `ErrorCode`, event ID, and reason for every rejected event on that day.

At the end, the report prints the three individual `E10` instalment entries (`BHD 3.334`, `BHD 3.333`, `BHD 3.333`).

## Key design decisions

- **Money as exact integer minor units (`Money.minor: int`)** — rejects binary `float` and `bool` at construction, enforces currency exponents (`AED`: 2, `BHD`: 3), and uses `fractions.Fraction` for interest accrual and rounding allocation so zero floating-point error can enter at any stage.
- **Strictly append-only storage** — events, outcomes, ledger entries, authorization transitions, errors, and day snapshots are frozen dataclasses stored in append-only lists exposed externally as tuples. Reversals append compensating `REVERSAL` entries referencing the original event.
- **Processing day vs. value date** — `processing_day` advances monotonically and rejects events targeting closed days; `value_date` must satisfy `1 <= value_date <= processing_day`. End-of-day fee sweeps evaluate every `value_date` from `1..day` chronologically, using an `(account_id, value_date)` guard so each day can be charged at most once.
- **Interest allocation** — daily interest (`0.04%` = `4/10,000`) accrues only on positive closing ledger balances. At the end of Day 6, the capitalized total is `round_half_up(sum(exact_daily_accruals))`, and daily rounded accruals are allocated via the **largest-remainder (Hamilton) method** with earliest-day tie-breaking so their sum equals the capitalized total exactly.
- **Why Python stdlib** — keeps the six-day core readable, strongly typed (`from __future__ import annotations`, frozen dataclasses, `Enum`), exact by construction (`int`, `Decimal`, `Fraction`), and runnable with no build step or package manager.

## Summary of final Day 6 results

| Account | Pre-interest closing | Interest capitalized | Final closing | Cumulative fees |
|---|---:|---:|---:|---:|
| `ACC-001` | `AED 390.00` | `AED 0.92` | `AED 390.92` | `AED 75.00` |
| `ACC-002` | `BHD 10.000` | `BHD 0.008` | `BHD 10.008` | `BHD 0.000` |

See `REJECTED.md` for the full evaluation of all eight acceptance criteria (four rejected: #2, #6, #7, #8) and `AMBIGUITIES.md` for how every underspecified rule was resolved.

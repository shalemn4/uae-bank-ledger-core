# Worklog

Real development log recorded as work progresses (timestamps in IST, UTC+05:30).

## 2026-12-19

- **22:27** — Inspected workspace (`c:\shalem\Assignement\UAE bank`): empty directory, not yet a git repository. Checked installed toolchains: Python 3.14.3, Node v22.14.0, Go 1.23.0, Git 2.45.1.
- **22:27** — Chose **Python 3.14 (stdlib only)** for zero external dependencies, arbitrary-precision integer arithmetic (`int`) for currency minor units, exact rational arithmetic (`fractions.Fraction`) for interest accrual and remainder allocation, frozen dataclasses for immutable records, and built-in `unittest` for reproducible execution.
- **22:28** — Initialized Git repository and analyzed the full specification: traced E1–E10 across Days 1–6 by hand, checked both interpretations of E6 (reject vs. force-post) and E9 (keep fees vs. waive fees), verified rounding discrepancies on ACC-001 daily interest (`0.93` vs. `0.92` AED) and ACC-002 BHD instalment split (`3.334, 3.333, 3.333`), and evaluated all 8 acceptance criteria.
- **22:29** — Implemented core ledger modules (`ledger/money.py`, `ledger/events.py`, `ledger/engine.py`, `ledger/replay.py`, `run_replay.py`) using exact integer minor units, `Fraction`-based interest calculation with largest-remainder allocation, and append-only immutable records for events, entries, and authorization transitions.
- **22:29** — Ran `python run_replay.py` and verified all six days match hand calculations: ACC-001 closes at `AED 390.92` (pre-interest `AED 390.00`, interest `AED 0.92`, cumulative fees `AED 75.00`); ACC-002 closes at `BHD 10.008` (instalments `3.334, 3.333, 3.333`, interest `BHD 0.008`). Changed Day 5/6 balance-history label to "as of Day N" so Day 6 post-capitalization balance is unambiguously labeled.
- **22:30** — Added 30 unit and end-to-end replay tests (`tests/test_money.py`, `tests/test_ledger.py`, `tests/test_replay.py`) covering currency precision, float rejection, rounding allocation, hold/available separation, authorization lifecycle, validation errors, backdated fee cascades, determinism, and all 8 acceptance criteria. Ran `python -m unittest discover -s tests -v`: 30 passed in 0.024s.
- **22:30** — Added isolated intentional failing test (`intentional_failures/test_fee_waiver_limitation.py`) exposing the absence of automatic compensating fee-reversal entries when E9 reverses E7. Verified exit code 1 with `AssertionError: Money(minor=7500, ...) != Money(minor=0, ...)`.
- **22:31** — Re-ran `python run_replay.py` after updating the balance-history label to `"Value-date balance history (as of Day N)"` and confirmed every Day 1–6 figure, fee entry, authorization state, error, interest accrual, and E10 instalment entry.
- **22:31** — Authored `README.md`, `NUMBERS.md`, `AMBIGUITIES.md` (12 resolved ambiguities), and `REJECTED.md` (all 8 acceptance criteria evaluated, 4 rejected: #2, #6, #7, #8, plus 7 abandoned approaches).

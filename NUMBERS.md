# Numbers and Constants

Every meaningful numeric constant, scale, and rounding choice in the implementation is documented below, distinguishing specification mandates from engineering decisions.

| Constant / Choice | Value | Where used | Source |
|---|---:|---|---|
| AED decimal places (`scale`) | `2` (`100` fils) | `ledger/money.py` (`Currency.AED`) | Specification (ISO-4217) |
| BHD decimal places (`scale`) | `3` (`1000` fils) | `ledger/money.py` (`Currency.BHD`) | Specification (ISO-4217) |
| Overdraft fee (AED) | `AED 25.00` (`2500` minor units) | `ledger/engine.py` (`DEFAULT_OVERDRAFT_FEES`) | Specification |
| Daily interest rate | `4 / 10_000` (`0.04%` / day) | `ledger/engine.py` (`DEFAULT_DAILY_INTEREST_RATE`) | Specification |
| Interest capitalization day | `6` (end of Day 6) | `ledger/engine.py` (`DEFAULT_CAPITALIZATION_DAY`) | Specification |
| Opening balances | `0.00 AED`, `0.000 BHD` | `ledger/replay.py` (`build_assessment_accounts`) | Specification |
| Instalment count (`E10`) | `3` | `ledger/replay.py` (`E10`) | Specification |
| Rounding half threshold | `2 * remainder >= denominator` (half-up) | `ledger/money.py` (`round_half_up`) | Implementation choice |
| Tie-break order (largest remainder) | Earliest day first (`(-frac, idx)`) | `ledger/money.py` (`allocate_largest_remainder`) | Implementation choice |
| Instalment remainder placement | First `remainder` instalments `+1` minor unit | `ledger/money.py` (`Money.split_equal`) | Implementation choice |
| Initial sequence numbers | `1` (`L0001`, auth seq `1`, Day `1`) | `ledger/engine.py` | Implementation choice |

## Rationale and sensitivity to halving

### 1. Currency exponents — `AED = 2` (`scale = 100`), `BHD = 3` (`scale = 1000`)
- **Why selected:** Required by the specification and ISO-4217. Storing `Money.minor` as Python `int` preserves exact integer sums with zero binary floating-point drift.
- **Why half would be wrong:** Halving the exponent (`AED = 1`, `BHD = 1.5` — not even a valid integer scale!) destroys sub-unit precision: `AED 0.92`, `AED 0.17`, and `BHD 3.334` cannot even be represented. Every fee, interest accrual, and instalment split would suffer catastrophic rounding loss.

### 2. Overdraft fee — `AED 25.00` (`2500` minor units)
- **Why selected:** Fixed directly by Section 4 ("Overdraft fee: AED 25.00").
- **Why half (`AED 12.50`) would be wrong:** Violates the non-negotiable specification directly. In this replay, halving the fee changes Day 2 post-fee balance (`-382.50` vs. `-395.00`), Day 3 (`+17.50` vs. `+5.00`), Day 4 (`-180.00` vs. `-205.00`), Day 5 (`-192.50` vs. `-230.00`), cumulative fees (`AED 37.50` vs. `AED 75.00`), Day 6 pre-interest balance (`AED 427.50` vs. `AED 390.00`), and Day 6 capitalized interest.

### 3. Daily interest rate — `Fraction(4, 10_000)` (`0.04%` per day)
- **Why selected:** Exact rational representation of `0.04%` (`0.0004`) from Section 4, avoiding binary float error (`0.0004` is a repeating binary fraction in IEEE 754).
- **Why half (`2 / 10_000`, `0.02%`) would be wrong:** Directly violates the specification and cuts capitalized interest in half: `ACC-001` drops from `AED 0.92` (`0.9180` exact) to `AED 0.46` (`0.4590` exact), and `ACC-002` drops from `BHD 0.008` to `BHD 0.004`.

### 4. Interest capitalization day — `6`
- **Why selected:** Required by Section 4 ("Interest must capitalize as a single credit at the end of Day 6").
- **Why half (`Day 3`) would be wrong:** Capitalizing at Day 3 splits interest into an early Day 3 credit (which would then compound during Days 4–6) and omits Days 4–6 from the required single capitalization event. It also capitalizes interest *before* late-arriving `E7` (Day 5) and `E9` (Day 6) have settled the historical Day 2–6 balances, producing wrong principal bases.

### 5. Rounding half-up threshold — `2 * remainder >= denominator`
- **Why selected:** Exact integer comparison implementing symmetric `ROUND_HALF_UP` (half away from zero) without converting to `float`. Standard in retail banking customer-facing calculations.
- **Why half (`remainder >= denominator`, i.e., `1 * remainder >= denominator`) would be wrong:** Since `remainder < denominator` always holds for `divmod`, that condition is never true and degenerates `round_half_up` into truncation/flooring, systematically under-crediting interest (e.g., `91.8` fils would truncate to `91` instead of rounding to `92`).

### 6. Largest-remainder tie-break — earliest day first (`idx`)
- **Why selected:** In `ACC-001`, Days 4, 5, and 6 share an identical fractional remainder of `0.6` fils (`16.6`, `15.6`, `15.6`). Ranking by `(-frac, idx)` is completely deterministic and reproducible across replays, assigning the 2 remaining fils to Days 4 and 5 (`0.17, 0.16, 0.15`).
- **Why half / arbitrary order would be wrong:** Using an unstable or non-deterministic tie-break (or halving the priority key) breaks replay determinism and makes audit reconciliation impossible.

### 7. Instalment remainder placement — first `remainder` instalments receive `+1` minor unit
- **Why selected:** `divmod(abs(minor), parts)` guarantees exact conservation (`sum == total`) and minimum spread (max difference between any two instalments is 1 minor unit). For `E10` (`10000` fils ÷ `3`), this yields `3.334, 3.333, 3.333` (`sum = 10.000`).
- **Why half would be wrong:** Distributing half the remainder (`0.5` fils) is impossible in exact minor units without breaking currency precision, and rounding every instalment up (`3.334 × 3 = 10.002`) creates 2 fils out of thin air.

### 8. Sequence starting indices — `1` (`L0001`, auth seq `1`, Day `1`)
- **Why selected:** Matches the specification's 1-based numbering (`Day 1` through `Day 6`, `E1` through `E10`, instalment `1/3` through `3/3`).
- **Why half (`0.5`) would be wrong:** Sequence numbers and calendar day indices are discrete integers; fractional indices are meaningless and break chronological ordering comparisons.

## Overdraft fee on non-AED accounts

`DEFAULT_OVERDRAFT_FEES` configures only `Currency.AED: Money.of("25.00", Currency.AED)`. No BHD overdraft fee was specified in the prompt, so no invented BHD fee constant was introduced. `ACC-002` remains non-negative across Days 1–6. If a BHD overdraft product is later added, its fee schedule must be supplied explicitly in `LedgerEngine(overdraft_fees=...)`.

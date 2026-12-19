# Rejected Acceptance Criteria and Abandoned Approaches

## Part 1 — Independent evaluation of all eight acceptance criteria

Summary table:

| # | Statement (shortened) | Verdict | Key reason |
|---|---|---|---|
| 1 | Day 2 closing balance at end of Day 5 (pre-fee) is `AED -370.00` | **ACCEPT** | `1,200.00 - 950.00 - 620.00 = -370.00` |
| 2 | `E7` causes exactly one overdraft fee, on Day 2 | **REJECT** | Causes **3** fees: Days 2, 4, and 5 (`AED 75.00` total) |
| 3 | Day 4 settlement of `Auth-A` must be accepted | **ACCEPT** | Active hold (`AED 200.00`) covers `AED 185.00`; ledger balance `AED 650.00` |
| 4 | Unknown authorization settlement must be rejected; no funds leave | **ACCEPT*** | Enforces referential integrity (`UNKNOWN_AUTHORIZATION`); see card-clearing caveat below |
| 5 | *If* `Auth-B` is approved, its hold reduces available, not ledger | **ACCEPT** | Valid rule invariant — though `Auth-B` is actually **declined** on Day 5 |
| 6 | After `E9`, all balances and fees return to pre-`E7` values | **REJECT** | Append-only fees (`AED 75.00`) remain; Day 6 pre-interest is `AED 390.00`, not `465.00`; `E8` remains declined |
| 7 | The three BHD instalments in `E10` must each be `BHD 3.334` | **REJECT** | `3 × 3.334 = 10.002 != 10.000`; violates conservation of money |
| 8 | Discard remainder if daily interest accruals don't sum to total | **REJECT** | Directly contradicts the non-negotiable rule; exact total is `AED 0.92` vs. naive `0.93` |

---

### Detailed analysis of every REJECTED criterion

#### Criterion 2 — REJECTED
> "E7 causes exactly one overdraft fee to be assessed, on Day 2."

- **Why incorrect:** Evaluating closing ledger balances (`value_date <= day`) across Days 1–5 once `E7` (`-620.00`, `value_date = Day 2`) is posted produces **three** negative days, not one:
  - Day 1: `1,200.00 - 950.00 = +250.00` (no fee)
  - Day 2: `250.00 - 620.00 = -370.00` (**Fee #1**, `AED 25.00`, `vd Day 2` → post-fee `-395.00`)
  - Day 3: `-395.00 + 400.00 = +5.00` (no fee — narrowly positive!)
  - Day 4: `+5.00 - 185.00 = -180.00` (**Fee #2**, `AED 25.00`, `vd Day 4` → post-fee `-205.00`)
  - Day 5: `-205.00` (**Fee #3**, `AED 25.00`, `vd Day 5` → post-fee `-230.00`)
  (Note: Even ignoring the fee cascade altogether, pre-fee balances are Day 2 `-370.00`, Day 3 `+30.00`, Day 4 `-155.00`, Day 5 `-155.00` — still 3 negative days!)
- **Contradicted rule / event:** Section 4 ("Assessed once per day per account when that day's closing ledger balance is negative. Closing ledger balance includes all entries with value_date less than or equal to the day being evaluated.") combined with `E7`, `E4`, and `E5`.
- **Correct implementation behavior:** `close_day(5)` sweeps `eval_day = 1..5` chronologically and books three immutable `OVERDRAFT_FEE` entries (`L0009` vd Day 2, `L0010` vd Day 4, `L0011` vd Day 5), totaling `AED 75.00`. Verified by `test_criterion_2_rejected_e7_causes_three_fees_not_one`.

#### Criterion 6 — REJECTED
> "After E9, all balances and fees return to their pre-E7 values."

- **Why incorrect:** Three independent facts break this claim:
  1. **Append-only ledger permanence:** `E9` reverses **`E7` only** (by appending a compensating `+620.00` entry with `value_date = Day 2`). It does not delete `E7` or the three fee entries (`L0009–L0011`) assessed on Day 5.
  2. **No automatic fee-waiver rule exists in the specification:** Keeping those fees leaves Day 2–6 balances `AED 75.00` lower than pre-`E7`:
     - Pre-`E7` Day 4/5/6 balance (pre-interest): `AED 465.00`, cumulative fees `AED 0.00`, interest `AED 1.02` (`1.0180` exact).
     - Actual Day 6 balance (pre-interest): `AED 390.00`, cumulative fees `AED 75.00`, interest `AED 0.92` (`0.9180` exact), final `AED 390.92`.
  3. **Irreversible real-time decision on Day 5:** Even if a bank adopted an automatic fee-waiver policy appending compensating `FEE_REVERSAL` credits, `Auth-B` (`E8`) was evaluated and **declined on Day 5** while `E7` was active. Reversing `E7` on Day 6 cannot retroactively approve a past point-of-sale decline, and the append-only audit trail permanently contains `E7`, `E9`, and the original fee entries.
- **Contradicted rule / event:** Section 4 (Append-only ledger) and `E7`/`E8`/`E9`.
- **Correct implementation behavior:** `E9` appends a compensating `REVERSAL` entry (`+620.00`, `vd Day 2`), leaving `E7` and all three fee entries intact (`AED 75.00` cumulative fees, `AED 390.00` pre-interest). Verified by `test_criterion_6_rejected_e9_does_not_restore_pre_e7_fees_or_balances` and contrasted in `intentional_failures/test_fee_waiver_limitation.py`.

#### Criterion 7 — REJECTED
> "The three BHD instalments in E10 must each be BHD 3.334."

- **Why incorrect:** `3 × BHD 3.334 = BHD 10.002` (`10,002` fils), which exceeds the event amount `BHD 10.000` (`10,000` fils) by `BHD 0.002` (`2` fils). That creates money out of thin air and breaks ledger conservation.
- **Contradicted rule / event:** Section 3 (BHD 3 decimal places exactness) and `E10` (`BHD 10.000`, three equal instalments).
- **Correct implementation behavior:** `Money.split_equal(3)` uses exact integer `divmod(10000, 3) = (3333, 1)` with front-loaded remainder distribution, producing `BHD 3.334`, `BHD 3.333`, and `BHD 3.333`, whose sum is strictly `BHD 10.000`. Verified by `test_criterion_7_rejected_bhd_instalments_sum_exactly_to_10_000`.

#### Criterion 8 — REJECTED
> "If the rounded daily interest accruals do not sum to the capitalized total, the remainder is discarded."

- **Why incorrect:** Directly violates Section 4, which mandates: *"The rounded daily accruals must sum exactly to the capitalized total. Do not silently discard rounding remainders."* In `ACC-001`, the discrepancy actually occurs in the replay:
  - Daily exact accruals (`0.04%` of `250, 225, 625, 415, 390, 390`): `0.1000, 0.0900, 0.2500, 0.1660, 0.1560, 0.1560` AED.
  - Exact sum: `0.9180` AED → `round_half_up` capitalized total = **`AED 0.92`**.
  - Naive independently rounded daily accruals: `0.10 + 0.09 + 0.25 + 0.17 + 0.16 + 0.16 = AED 0.93` (**`+0.01` AED** discrepancy!).
- **Contradicted rule:** Section 4 (Daily interest).
- **Correct implementation behavior:** `allocate_largest_remainder` allocates rounded daily minor units (`0.10, 0.09, 0.25, 0.17, 0.16, 0.15`) so their sum equals **`AED 0.92`** exactly with zero discarded remainder. Verified by `test_criterion_8_rejected_daily_interest_sums_exactly_to_capitalized_total`.

---

### Notes on ACCEPTED criteria (including subtle caveats)

- **Criterion 1 (ACCEPT):** Before `close_day(5)` fees, entries on `ACC-001` with `value_date <= 2` are `E1 (+1,200.00)`, `E2 (-950.00)`, and `E7 (-620.00)`. Sum = `AED -370.00`. (`E3` is a hold and does not affect ledger balance; `E6` has `vd Day 4`.)
- **Criterion 3 (ACCEPT):** On Day 4, `Auth-A` is `ACTIVE` (hold `AED 200.00`), ledger balance is `AED 650.00`, and `E5` settles for `AED 185.00 <= 200.00`. Settlement is accepted, full hold released, ledger drops to `AED 465.00`.
- **Criterion 4 (ACCEPT with caveat\*):** Against the explicit specification ("Validate settlement references", "Distinguish rejected events from accepted events", no force-post rule stated), rejecting `Auth-Z` (`UNKNOWN_AUTHORIZATION`) without debiting `ACC-001` is the correct behavior for this ledger core. *Caveat:* In real-world card-network clearing (ISO 8583 / Visa / Mastercard), unmatched presentments can sometimes force-post to protect merchant settlement guarantees, raising an exception/dispute workflow. That competing model is documented in `AMBIGUITIES.md` §4 along with its exact numeric impact (`AED 210.00` Day 6 pre-interest balance instead of `AED 390.00`).
- **Criterion 5 (ACCEPT as conditional invariant):** The statement says "*If* Auth-B is approved, its hold reduces available balance but not ledger balance" — which is true by definition. However, in the actual replay, **`Auth-B` is declined on Day 5** because `E7` leaves `available_balance = AED -155.00` (before Day 5 fees), so `-155.00 - 90.00 = -245.00 < 0`.

---

## Part 2 — Alternative engineering approaches considered and abandoned

1. **Binary floating-point (`float`) for amounts or interest rates**
   - *Abandoned because:* IEEE 754 cannot represent `0.10`, `0.0004`, or `0.001` exactly. Even `0.1 + 0.2 != 0.3` breaks equality checks and audit reconciliation. Replaced with `int` minor units + `fractions.Fraction`, with an explicit `TypeError` rejecting `float` inputs.

2. **Mutable `AuthorizationRecord` updated in place on settlement**
   - *Abandoned because:* Updating a record in place destroys historical state transitions and bends the append-only invariant. Replaced with append-only `AuthorizationTransition` records and a pure derived `authorization_view()` projection.

3. **Running / cumulative rounding for daily interest instead of largest remainder**
   - *Considered because:* Cumulative rounding (`round(cum_exact) - booked_so_far`) also guarantees exact conservation and works incrementally day-by-day.
   - *Abandoned for this 6-day engine because:* On `ACC-001`'s identical Days 4–6 fractional parts (`0.6, 0.6, 0.6`), cumulative rounding assigns `0.17, 0.15, 0.16` based purely on sequence drift rather than fractional magnitude. Largest remainder (Hamilton) is cleaner for period recalculation after backdated events and satisfies the quota rule symmetrically (`0.17, 0.16, 0.15`).

4. **Plug-to-final-day rounding**
   - *Abandoned because:* Forces the final day to absorb all accumulated rounding drift across a period, potentially producing a per-day error `>= 1` minor unit on longer windows.

5. **Card-network force-posting for `E6` (`Auth-Z`)**
   - *Abandoned because:* The specification never authorizes debiting an account on an unmatched authorization ID and explicitly asks to validate settlement references and distinguish rejected events.

6. **Automatic compensating `FEE_REVERSAL` credits on `E9`**
   - *Abandoned (for the core engine) because:* No fee-waiver policy is defined in the specification. Silently inventing a fee-reversal rule would obscure an unrequested policy assumption. Kept strictly visible via `intentional_failures/test_fee_waiver_limitation.py` as an explicit assessment limitation.

7. **Third-party frameworks / packages (`pytest`, `pydantic`, ORMs, web layer)**
   - *Abandoned because:* Forbidden by scope constraints and adds zero value over Python 3.14 stdlib (`dataclasses`, `enum`, `decimal`, `fractions`, `unittest`).

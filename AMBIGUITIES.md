# Ambiguities and Resolutions

This document catalogs every material ambiguity found in the specification, the competing interpretations, the chosen resolution, why it is defensible, and its concrete financial impact.

Each entry distinguishes **explicit requirements** (from the specification) from **assumptions introduced by this implementation**.

---

## 1. Processing day vs. value date (and `E10` ordering in the event table)

- **What is unclear:** Section 5 lists `E10` (`processing_day = Day 5`, `ACC-002`) *after* `E9` (`processing_day = Day 6`, `ACC-001`), while also stating "Events must be processed in the order specified above." Separately, the spec does not explicitly forbid future-dated events (`value_date > processing_day`).
- **Competing interpretations:**
  1. Run events literally `E1..E10` without grouping by day (requiring Day 6 to start before Day 5 closes).
  2. Group events by `processing_day`, preserving the specified relative order within each day (`Day 5`: `E7, E8, E10`; `Day 6`: `E9`).
  3. Allow future value dates (`value_date > processing_day`) vs. reject them.
- **Chosen interpretation (assumption):** Group by `processing_day` while preserving specified order within each day, and reject `value_date > processing_day` (`INVALID_VALUE_DATE`) and events targeting already-closed days (`INVALID_PROCESSING_DAY`).
- **Why defensible:** Day 5 cannot close after Day 6 begins. Within each day, `E1..E2`, `E3`, `E4`, `E5..E6`, `E7..E8..E10`, and `E9` remain strictly ordered. Rejecting future value dates avoids booking forward-dated postings into an unmodeled pending queue.
- **Impact:** Because `E10` touches `ACC-002` (BHD) and `E9` touches `ACC-001` (AED), day grouping has zero cross-account balance difference here; it ensures Day 5's closing snapshot accurately reflects `BHD 10.000` on `ACC-002`.

## 2. Retroactive overdraft fee assessment for backdated entries (`E7`)

- **What is unclear:** The non-negotiable rule states the AED 25.00 overdraft fee is assessed once per day per account when `closing ledger balance (entries with value_date <= day) < 0`, and booked with `value_date = day`. It does not state explicitly whether a fee booked on Day 2 (`-25.00`) participates in evaluating Day 3, Day 4, and Day 5 (fee cascade), or whether fees are assessed only for the *newly backdated day* (`Day 2`).
- **Competing interpretations:**
  1. **Chronological value-date cascade (chosen):** At `close_day(day)`, sweep `eval_day = 1..day` in order. Whenever `(account, eval_day)` has no fee yet and its closing ledger balance (including any earlier fees booked with `value_date <= eval_day`) is negative, book a fee with `value_date = eval_day, processing_day = day`.
  2. **Pre-fee-only evaluation:** Check `closing_balance < 0` ignoring previously assessed fees (still produces 3 fees here: Day 2 `-370.00`, Day 4 `-155.00`, Day 5 `-155.00` — Day 3 is `+30.00`).
  3. **Single fee on backdated date only:** Charge only Day 2 (`AED 25.00`).
- **Chosen interpretation:** Option 1 (chronological value-date cascade with `(account_id, value_date)` idempotency guard).
- **Why defensible:** Directly implements the explicit rule that closing balance includes *all* entries with `value_date <= day` and fees are booked with `value_date = day`. Once Day 2's fee is booked with `value_date = Day 2`, it is legally part of Day 3's, Day 4's, and Day 5's opening basis.
- **Impact:** On Day 5, `E7` triggers three fees (`L0009` vd Day 2, `L0010` vd Day 4, `L0011` vd Day 5 = `AED 75.00` total). Day 3 lands at `-370 - 25 + 400 = +5.00` (narrowly avoiding a 4th fee!).

## 3. Reversal semantics and whether reversals waive previously assessed fees (`E9`)

- **What is unclear:** `E9` states "ACC-001 reverses E7, value_date Day 2." The spec does *not* state whether reversing a backdated debit automatically waives or reverses overdraft fees previously assessed because of that debit.
- **Competing interpretations:**
  1. **Strict append-only, no automatic fee waiver (chosen):** Append a compensating `REVERSAL` entry (`+620.00`, `vd Day 2`, `processing_day Day 6`). Existing fee entries remain permanently on the ledger; reversing fees requires an explicit separate waiver/adjustment event (not present in the event stream).
  2. **Automatic compensating fee reversal:** When `E9` removes the negative balances that triggered `L0009–L0011`, append three compensating `FEE_REVERSAL` credits (`+25.00` each on vd Days 2, 4, 5). Original entries remain append-only.
- **Chosen interpretation (explicit vs. assumption):** Explicit requirement: `E7` and all fees remain immutable; `E9` adds a compensating entry. Assumption: no automatic fee-waiver policy is applied because none is stated in Section 4 and `E9` reverses only `E7`.
- **Why defensible:** In financial systems, fee waivers are a distinct commercial/regulatory decision with their own accounting codes and approvals — silently generating unrequested credits on a reversal hides policy assumptions.
- **Impact:**
  - Under **Policy A (chosen)**: Day 6 pre-interest balance is `AED 390.00`, cumulative fees are `AED 75.00`, capitalized interest is `AED 0.92` (`0.9180` exact), final balance is `AED 390.92`.
  - Under **Policy B (automatic waiver)**: Day 6 pre-interest balance would be `AED 465.00`, net fees `AED 0.00`, capitalized interest `AED 1.02` (`1.0180` exact), final balance `AED 466.02`. Note that even under Policy B, **Auth-B (`E8`) would still have been declined on Day 5**, and historical records would still contain `E7` and the original fees.
  - This trade-off is intentionally surfaced by `intentional_failures/test_fee_waiver_limitation.py`.

## 4. Settlement validation for unknown authorizations (`E6` / `Auth-Z`)

- **What is unclear:** `E6` settles `Auth-Z` for `AED 180.00` with no preceding authorization. The spec does not state whether this ledger behaves like a strict closed-loop wallet (reject orphan settlements) or a card-scheme clearing engine (force-post unmatched presentments into a suspense/exception flow).
- **Competing interpretations:**
  1. **Strict referential validation / reject (chosen):** Reject any settlement whose `auth_id` is absent, belongs to another account, or is not `ACTIVE`. Book no ledger entry and record `UNKNOWN_AUTHORIZATION`.
  2. **Card-network force-post:** Accept and debit `AED 180.00` regardless of missing pre-auth (offline approvals, floor-limit taps, expired holds), flagging an exception for dispute/chargeback review.
- **Chosen interpretation (assumption):** Option 1 (strict rejection).
- **Why defensible:** Aligns directly with Section 9 ("Validate settlement references", "Distinguish rejected events from accepted events") and introduces no unauthorized force-post rule absent from Section 4.
- **Impact:**
  - Under **Rejection (chosen)**: `ACC-001` stays `AED 465.00` on Day 4, closes Day 6 at `AED 390.00` pre-interest (`AED 390.92` final).
  - Under **Force-post**: `ACC-001` would be `AED 285.00` on Day 4, still trigger 3 overdraft fees on Day 5 (`D2: -395.00, D3: +5.00, D4: -385.00, D5: -410.00`), close Day 6 at `AED 210.00` pre-interest, and earn `AED 0.70` interest (`0.7020` exact; naive rounding `0.69`).

## 5. Partial settlement behavior and over-settlement (`E5` / `Auth-A`)

- **What is unclear:** `Auth-A` holds `AED 200.00` (`E3`) and settles for `AED 185.00` (`E5`). The spec does not explicitly state whether the remaining `AED 15.00` stays held (awaiting a second partial capture) or is immediately released, nor what happens if a settlement exceeds its hold.
- **Competing interpretations:**
  1. **Single final capture, release excess (chosen):** One settlement transitions `Auth-A` to `SETTLED`, releases the entire `AED 200.00` hold, and debits `AED 185.00` — freeing `AED 15.00` back to available balance. Settlements exceeding the hold are rejected (`SETTLEMENT_EXCEEDS_HOLD`).
  2. **Multi-capture hold:** Retain `AED 15.00` as `ACTIVE` until explicit completion/expiry.
  3. **Incremental tolerance / over-capture:** Permit settlements up to a percentage tolerance above the hold (common in tips/gas/FX).
- **Chosen interpretation (assumption):** Option 1 (single final settlement `<= hold_amount`).
- **Why defensible:** Section 5 says "Auth-A settles for AED 185.00" with no indication of follow-up captures or tolerance percentages.
- **Impact:** After `E5` on Day 4, active holds drop to `AED 0.00` and available balance equals ledger balance (`AED 465.00`).

## 6. Authorization lifecycle: expiry and cancellation

- **What is unclear:** `Auth-B` is never settled within the six-day window, and Section 9 asks to define the consequences of settlement, reversal, expiry, and cancellation. No expiry duration (e.g., 7 days) is specified.
- **Competing interpretations:**
  1. **No implicit auto-expiry; explicit transitions only (chosen):** Holds remain `ACTIVE` until explicitly transitioned via settlement, `expire_authorization(...)`, or `cancel_authorization(...)`.
  2. **Fixed TTL auto-expiry** (e.g., 3 or 7 days).
- **Chosen interpretation (assumption):** Option 1 (no invented TTL constant; explicit lifecycle methods implemented and tested). In the actual replay, `Auth-B` is declined on Day 5 (`INSUFFICIENT_AVAILABLE_BALANCE`) so it never creates an active hold anyway.
- **Why defensible:** Avoids fabricating an arbitrary expiry window without spec support while modeling the complete append-only lifecycle (`ACTIVE -> SETTLED | EXPIRED | CANCELLED`).
- **Impact:** Zero unrequested hold releases during Days 1–6; full lifecycle transitions are verified in `tests/test_ledger.py`.

## 7. Interest calculation timing and rounding allocation

- **What is unclear:** Section 4 mandates: `0.04%`/day on positive closing balances, daily accruals rounded to currency precision, single capitalization credit end of Day 6, and rounded daily accruals must sum *exactly* to the capitalized total — without specifying *which* exact rounding/allocation algorithm to use or whether capitalization uses pre- or post-`E9` restated balances.
- **Competing interpretations:**
  1. **Compute at capitalization from final restated Days 1–6 balances + Largest Remainder (Hamilton) allocation (chosen):** Compute exact rational accruals on final closing balances (Days 1–6), set target total to `round_half_up(sum(exact))`, and allocate minor units by descending fractional remainder with earliest-day tie-breaking.
  2. **Cumulative (running) rounding:** Round running exact sum day-by-day and book the incremental difference (`0.10, 0.09, 0.25, 0.17, 0.15, 0.16` — same total `AED 0.92`, slightly less symmetric on Days 5–6).
  3. **Plug remainder to Day 6:** Independently round Days 1–5 and force Day 6 to absorb the difference.
  4. **Naive independent rounding (explicitly forbidden):** `0.10 + 0.09 + 0.25 + 0.17 + 0.16 + 0.16 = AED 0.93` ≠ `0.92` (`round_half_up(0.9180)`).
- **Chosen interpretation (assumption):** Option 1 (Hamilton largest remainder anchored to `round_half_up(sum_exact)`).
- **Why defensible:** Satisfies the quota rule (`|allocated - exact| < 1 fil` for every day), avoids biasing Day 6 as a dump bucket, handles identical fractional parts deterministically, and requires zero discarded remainder.
- **Impact:** `ACC-001` allocates `0.10, 0.09, 0.25, 0.17, 0.16, 0.15` = **`AED 0.92`** exact (exact rational sum `0.9180 AED`). `ACC-002` accrues `0, 0, 0, 0, 0.004, 0.004` = **`BHD 0.008`** exact.

## 8. BHD instalment remainder distribution (`E10`)

- **What is unclear:** "BHD 10.000, posted as three equal instalments" is mathematically impossible in 3-decimal integer minor units (`10000 % 3 == 1`). The spec does not specify which instalment receives the extra 1 fil.
- **Competing interpretations:**
  1. **Front-loaded remainder (chosen):** `3.334, 3.333, 3.333` (first `remainder` instalments get `+1` fil).
  2. **Back-loaded remainder:** `3.333, 3.333, 3.334` (final instalment absorbs remainder).
  3. **Equal rounded up (`3.334 × 3 = 10.002`):** Violates conservation of money.
- **Chosen interpretation (assumption):** Option 1 (front-loaded remainder via `divmod`).
- **Why defensible:** Exact conservation (`sum == 10.000 BHD`), max difference between instalments is 1 fil, deterministic across any currency and instalment count.
- **Impact:** `ACC-002` receives three entries totaling strictly `BHD 10.000`.

## 9. Same-day event ordering and authorization check timing (`E7` then `E8` on Day 5)

- **What is unclear:** On Day 5, `E7` (backdated debit `AED 620.00`) precedes `E8` (`Auth-B`, hold `AED 90.00`). Does `E8` evaluate against the ledger balance *before* `close_day(5)` fees (`-155.00`) or *after* Day 2/4 retroactive fees (`-205.00`)?
- **Chosen interpretation:** Evaluate `E8` strictly against booked entries at the moment `E8` is processed (`-155.00` pre-fee).
- **Why defensible:** Fees are assessed at end-of-day close, not intraday on event ingestion.
- **Impact:** Both `-155.00 - 90.00 = -245.00` and `-205.00 - 90.00 = -295.00` are negative, so `Auth-B` is declined identically under either timing.

## 10. Overdraft fee currency for `ACC-002` (BHD)

- **What is unclear:** Section 4 specifies only `AED 25.00` for the overdraft fee; it does not state a BHD equivalent fee.
- **Chosen interpretation (assumption):** Configure overdraft fee only for `AED` rather than inventing an arbitrary FX-converted BHD fee. Documented in `NUMBERS.md`.
- **Impact:** None in the six-day replay (`ACC-002` never goes negative). A future BHD overdraft product requires explicit configuration.

## 11. Event validation and error handling semantics

- **What is unclear:** Section 9 requires invalid events to be observable and separated from accepted events, without prescribing exceptions vs. structured error records.
- **Chosen interpretation:** `apply_event` records every event and outcome immutably in append-only logs, returning `EventOutcome(status=REJECTED, error=EventError(...))` for business/validation rejections (no financial entry booked) instead of crashing the replay stream. Programmer misuse (e.g., passing `float` to `Money.of`, closing an already-closed day) still raises explicit exceptions.
- **Impact:** `E6` (`UNKNOWN_AUTHORIZATION`) and `E8` (`INSUFFICIENT_AVAILABLE_BALANCE`) are cleanly logged and visible on Days 4 and 5 while the remaining stream completes deterministically.

## 12. Reversal eligibility and scope

- **What is unclear:** Can a reversal target an authorization, settlement, fee, or another reversal? Can an event be reversed twice? What if `E9` used a different value date than `E7`?
- **Chosen interpretation:** Reversals may target accepted `CREDIT` or `DEBIT` events once only (`ALREADY_REVERSED`, `TARGET_NOT_REVERSIBLE`, `REVERSAL_ACCOUNT_MISMATCH`), supporting multi-instalment targets by booking one compensating entry per original entry. The reversal's `value_date` comes explicitly from the reversal event (`Day 2` for `E9`).
- **Impact:** Rejects duplicate reversals cleanly while preserving full append-only audit trails (verified in `tests/test_ledger.py`).

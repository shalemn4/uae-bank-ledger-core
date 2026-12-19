"""Append-only in-memory account ledger engine."""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction

from ledger.events import (
    AccountConfig,
    AccountDaySnapshot,
    AuthorizationStatus,
    AuthorizationTransition,
    AuthorizationView,
    DailyInterestAccrual,
    DaySnapshot,
    EntryKind,
    ErrorCode,
    EventError,
    EventOutcome,
    EventStatus,
    EventType,
    LedgerEntry,
    LedgerEvent,
)
from ledger.money import (
    Currency,
    Money,
    allocate_largest_remainder,
    round_half_up,
)

DEFAULT_DAILY_INTEREST_RATE = Fraction(4, 10_000)  # 0.04% per day
DEFAULT_CAPITALIZATION_DAY = 6
DEFAULT_OVERDRAFT_FEES: Mapping[Currency, Money] = {
    Currency.AED: Money.of("25.00", Currency.AED),
}


class LedgerEngine:
    """Deterministic, append-only ledger separating event history from derived state."""

    def __init__(
        self,
        *,
        daily_interest_rate: Fraction = DEFAULT_DAILY_INTEREST_RATE,
        capitalization_day: int = DEFAULT_CAPITALIZATION_DAY,
        overdraft_fees: Mapping[Currency, Money] | None = None,
    ) -> None:
        if daily_interest_rate < 0:
            raise ValueError("daily_interest_rate must be non-negative")
        if capitalization_day < 1:
            raise ValueError("capitalization_day must be >= 1")

        self.daily_interest_rate = daily_interest_rate
        self.capitalization_day = capitalization_day
        self.overdraft_fees: dict[Currency, Money] = dict(
            DEFAULT_OVERDRAFT_FEES if overdraft_fees is None else overdraft_fees
        )
        for currency, fee in self.overdraft_fees.items():
            if fee.currency is not currency or not fee.is_positive:
                raise ValueError(f"Invalid overdraft fee {fee} for {currency.code}")

        self._accounts: dict[str, AccountConfig] = {}
        self._events: list[LedgerEvent] = []
        self._event_ids: set[str] = set()
        self._outcomes: list[EventOutcome] = []
        self._outcomes_by_event_id: dict[str, EventOutcome] = {}
        self._entries: list[LedgerEntry] = []
        self._auth_transitions: list[AuthorizationTransition] = []
        self._errors: list[EventError] = []
        self._snapshots: list[DaySnapshot] = []
        self._closed_days: set[int] = set()
        self._reversed_event_ids: set[str] = set()
        self._assessed_fee_keys: set[tuple[str, int]] = set()
        self._current_day: int = 0
        self._next_entry_seq: int = 1
        self._next_auth_seq: int = 1

    # --- Read-only append-only views ---

    @property
    def accounts(self) -> Mapping[str, AccountConfig]:
        return dict(self._accounts)

    @property
    def events(self) -> tuple[LedgerEvent, ...]:
        return tuple(self._events)

    @property
    def outcomes(self) -> tuple[EventOutcome, ...]:
        return tuple(self._outcomes)

    @property
    def entries(self) -> tuple[LedgerEntry, ...]:
        return tuple(self._entries)

    @property
    def authorization_transitions(self) -> tuple[AuthorizationTransition, ...]:
        return tuple(self._auth_transitions)

    @property
    def errors(self) -> tuple[EventError, ...]:
        return tuple(self._errors)

    @property
    def snapshots(self) -> tuple[DaySnapshot, ...]:
        return tuple(self._snapshots)

    # --- Account setup ---

    def open_account(self, config: AccountConfig) -> None:
        if config.account_id in self._accounts:
            raise ValueError(f"Account {config.account_id} already exists")
        self._accounts[config.account_id] = config

    # --- Derived balance and authorization queries ---

    def ledger_balance(
        self, account_id: str, *, as_of_value_date: int | None = None
    ) -> Money:
        account = self._require_account(account_id)
        total = account.opening_balance
        for entry in self._entries:
            if entry.account_id != account_id:
                continue
            if as_of_value_date is not None and entry.value_date > as_of_value_date:
                continue
            total += entry.signed_amount
        return total

    def authorization_view(self, auth_id: str) -> AuthorizationView | None:
        transitions = [t for t in self._auth_transitions if t.auth_id == auth_id]
        if not transitions:
            return None
        first = transitions[0]
        last = transitions[-1]
        return AuthorizationView(
            auth_id=auth_id,
            account_id=first.account_id,
            hold_amount=first.hold_amount,
            created_day=first.processing_day,
            value_date=first.value_date,
            status=last.status,
            settled_amount=last.settled_amount,
            last_transition_day=last.processing_day,
        )

    def authorizations_for_account(
        self, account_id: str
    ) -> tuple[AuthorizationView, ...]:
        self._require_account(account_id)
        seen: list[str] = []
        for transition in self._auth_transitions:
            if transition.account_id == account_id and transition.auth_id not in seen:
                seen.append(transition.auth_id)
        return tuple(
            view for auth_id in seen if (view := self.authorization_view(auth_id)) is not None
        )

    def active_holds_total(
        self, account_id: str, *, as_of_value_date: int | None = None
    ) -> Money:
        account = self._require_account(account_id)
        latest_by_auth: dict[str, AuthorizationTransition] = {}
        for transition in self._auth_transitions:
            if transition.account_id != account_id:
                continue
            if (
                as_of_value_date is not None
                and transition.value_date > as_of_value_date
            ):
                continue
            latest_by_auth[transition.auth_id] = transition

        total = Money.zero(account.currency)
        for transition in latest_by_auth.values():
            if transition.status is AuthorizationStatus.ACTIVE:
                total += transition.hold_amount
        return total

    def available_balance(
        self, account_id: str, *, as_of_value_date: int | None = None
    ) -> Money:
        return self.ledger_balance(
            account_id, as_of_value_date=as_of_value_date
        ) - self.active_holds_total(account_id, as_of_value_date=as_of_value_date)

    def compute_interest_schedule(
        self, account_id: str, *, through_day: int
    ) -> tuple[DailyInterestAccrual, ...]:
        """Compute daily interest accruals for days 1..through_day with exact allocation.

        Daily exact accruals use 0.04% on positive closing ledger balances only.
        The rounded capitalized total is round_half_up(sum of exact daily accruals),
        and individual daily rounded accruals are allocated via largest remainder so
        their sum equals the capitalized total with zero discarded remainder.
        """
        account = self._require_account(account_id)
        balances = [
            self.ledger_balance(account_id, as_of_value_date=day)
            for day in range(1, through_day + 1)
        ]
        exact_minors = [
            balance.minor * self.daily_interest_rate
            if balance.is_positive
            else Fraction(0)
            for balance in balances
        ]
        target_total_minor = round_half_up(sum(exact_minors, Fraction(0)))
        allocated_minors = allocate_largest_remainder(exact_minors, target_total_minor)

        return tuple(
            DailyInterestAccrual(
                day=day,
                closing_balance=balance,
                exact_minor=exact_minor,
                allocated_minor=allocated_minor,
                allocated_amount=Money.from_minor(allocated_minor, account.currency),
            )
            for day, balance, exact_minor, allocated_minor in zip(
                range(1, through_day + 1),
                balances,
                exact_minors,
                allocated_minors,
                strict=True,
            )
        )

    # --- Event processing ---

    def apply_event(self, event: LedgerEvent) -> EventOutcome:
        """Validate and apply an event, preserving every record immutably."""
        self._events.append(event)

        if event.event_id in self._event_ids:
            return self._reject(
                event,
                ErrorCode.DUPLICATE_EVENT_ID,
                f"Duplicate event id {event.event_id!r}",
            )
        self._event_ids.add(event.event_id)

        if event.processing_day < 1 or event.processing_day < self._current_day:
            return self._reject(
                event,
                ErrorCode.INVALID_PROCESSING_DAY,
                f"Processing day {event.processing_day} is invalid "
                f"(current day is {self._current_day})",
            )
        if event.processing_day in self._closed_days:
            return self._reject(
                event,
                ErrorCode.INVALID_PROCESSING_DAY,
                f"Processing day {event.processing_day} is already closed",
            )
        if event.value_date < 1 or event.value_date > event.processing_day:
            return self._reject(
                event,
                ErrorCode.INVALID_VALUE_DATE,
                f"Value date Day {event.value_date} must be between Day 1 "
                f"and processing day Day {event.processing_day}",
            )

        self._current_day = event.processing_day

        if event.account_id not in self._accounts:
            return self._reject(
                event,
                ErrorCode.UNKNOWN_ACCOUNT,
                f"Unknown account {event.account_id!r}",
            )

        account = self._accounts[event.account_id]
        match event.event_type:
            case EventType.CREDIT:
                return self._apply_credit(event, account)
            case EventType.DEBIT:
                return self._apply_debit(event, account)
            case EventType.AUTHORIZATION:
                return self._apply_authorization(event, account)
            case EventType.SETTLEMENT:
                return self._apply_settlement(event, account)
            case EventType.REVERSAL:
                return self._apply_reversal(event, account)

    def _apply_credit(
        self, event: LedgerEvent, account: AccountConfig
    ) -> EventOutcome:
        if error := self._validate_amount(event, account):
            return error
        assert event.amount is not None
        if event.instalments < 1:
            return self._reject(
                event,
                ErrorCode.INVALID_INSTALMENT_COUNT,
                f"Instalment count must be >= 1, got {event.instalments}",
            )

        parts = event.amount.split_equal(event.instalments)
        entry_ids: list[str] = []
        for idx, part in enumerate(parts, start=1):
            note = event.description
            if event.instalments > 1:
                note = f"{note} (instalment {idx}/{event.instalments})".strip()
            entry = self._append_entry(
                source_event_id=event.event_id,
                account_id=account.account_id,
                kind=EntryKind.CREDIT,
                signed_amount=part,
                processing_day=event.processing_day,
                value_date=event.value_date,
                note=note,
                instalment_index=idx if event.instalments > 1 else None,
                instalment_count=event.instalments if event.instalments > 1 else None,
            )
            entry_ids.append(entry.entry_id)
        return self._accept(event, tuple(entry_ids))

    def _apply_debit(
        self, event: LedgerEvent, account: AccountConfig
    ) -> EventOutcome:
        if error := self._validate_amount(event, account):
            return error
        assert event.amount is not None
        entry = self._append_entry(
            source_event_id=event.event_id,
            account_id=account.account_id,
            kind=EntryKind.DEBIT,
            signed_amount=-event.amount,
            processing_day=event.processing_day,
            value_date=event.value_date,
            note=event.description,
        )
        return self._accept(event, (entry.entry_id,))

    def _apply_authorization(
        self, event: LedgerEvent, account: AccountConfig
    ) -> EventOutcome:
        if not event.auth_id:
            return self._reject(
                event,
                ErrorCode.MISSING_AUTHORIZATION_ID,
                "Authorization event requires auth_id",
            )
        if self.authorization_view(event.auth_id) is not None:
            return self._reject(
                event,
                ErrorCode.DUPLICATE_AUTH_ID,
                f"Authorization {event.auth_id!r} already exists",
            )
        if error := self._validate_amount(event, account):
            return error
        assert event.amount is not None

        current_available = self.available_balance(
            account.account_id, as_of_value_date=event.processing_day
        )
        projected_available = current_available - event.amount
        if projected_available.is_negative:
            return self._reject(
                event,
                ErrorCode.INSUFFICIENT_AVAILABLE_BALANCE,
                f"Authorization {event.auth_id} for {event.amount} declined: "
                f"available balance {current_available} would become {projected_available}",
            )

        self._append_auth_transition(
            auth_id=event.auth_id,
            account_id=account.account_id,
            status=AuthorizationStatus.ACTIVE,
            hold_amount=event.amount,
            processing_day=event.processing_day,
            value_date=event.value_date,
            source_event_id=event.event_id,
            note=event.description,
        )
        return self._accept(event, ())

    def _apply_settlement(
        self, event: LedgerEvent, account: AccountConfig
    ) -> EventOutcome:
        if not event.auth_id:
            return self._reject(
                event,
                ErrorCode.MISSING_AUTHORIZATION_ID,
                "Settlement event requires auth_id",
            )
        view = self.authorization_view(event.auth_id)
        if view is None:
            return self._reject(
                event,
                ErrorCode.UNKNOWN_AUTHORIZATION,
                f"Settlement references unknown authorization {event.auth_id!r}; "
                f"funds not debited",
            )
        if view.account_id != account.account_id:
            return self._reject(
                event,
                ErrorCode.AUTHORIZATION_ACCOUNT_MISMATCH,
                f"Authorization {event.auth_id!r} belongs to {view.account_id}, "
                f"not {account.account_id}",
            )
        if view.status is not AuthorizationStatus.ACTIVE:
            return self._reject(
                event,
                ErrorCode.AUTHORIZATION_NOT_ACTIVE,
                f"Authorization {event.auth_id!r} is {view.status.value}, not ACTIVE",
            )
        if error := self._validate_amount(event, account):
            return error
        assert event.amount is not None
        if event.amount > view.hold_amount:
            return self._reject(
                event,
                ErrorCode.SETTLEMENT_EXCEEDS_HOLD,
                f"Settlement {event.amount} exceeds hold {view.hold_amount} "
                f"for {event.auth_id}",
            )

        self._append_auth_transition(
            auth_id=view.auth_id,
            account_id=account.account_id,
            status=AuthorizationStatus.SETTLED,
            hold_amount=view.hold_amount,
            processing_day=event.processing_day,
            value_date=event.value_date,
            source_event_id=event.event_id,
            settled_amount=event.amount,
            note=event.description,
        )
        entry = self._append_entry(
            source_event_id=event.event_id,
            account_id=account.account_id,
            kind=EntryKind.DEBIT,
            signed_amount=-event.amount,
            processing_day=event.processing_day,
            value_date=event.value_date,
            note=f"Settlement of {view.auth_id}"
            + (
                f" (released unused hold {view.hold_amount - event.amount})"
                if event.amount < view.hold_amount
                else ""
            ),
        )
        return self._accept(event, (entry.entry_id,))

    def _apply_reversal(
        self, event: LedgerEvent, account: AccountConfig
    ) -> EventOutcome:
        if not event.target_event_id:
            return self._reject(
                event,
                ErrorCode.MISSING_REVERSAL_TARGET,
                "Reversal event requires target_event_id",
            )
        target_outcome = self._outcomes_by_event_id.get(event.target_event_id)
        if target_outcome is None or target_outcome.status is not EventStatus.ACCEPTED:
            return self._reject(
                event,
                ErrorCode.UNKNOWN_REVERSAL_TARGET,
                f"Reversal target {event.target_event_id!r} does not exist "
                f"or was not accepted",
            )
        if target_outcome.event.account_id != account.account_id:
            return self._reject(
                event,
                ErrorCode.REVERSAL_ACCOUNT_MISMATCH,
                f"Reversal target {event.target_event_id!r} belongs to "
                f"{target_outcome.event.account_id}, not {account.account_id}",
            )
        if target_outcome.event.event_type not in (EventType.CREDIT, EventType.DEBIT):
            return self._reject(
                event,
                ErrorCode.TARGET_NOT_REVERSIBLE,
                f"Cannot reverse event type {target_outcome.event.event_type.value}",
            )
        if event.target_event_id in self._reversed_event_ids:
            return self._reject(
                event,
                ErrorCode.ALREADY_REVERSED,
                f"Event {event.target_event_id!r} has already been reversed",
            )

        target_entries = [
            entry for entry in self._entries if entry.source_event_id == event.target_event_id
        ]
        if not target_entries:
            return self._reject(
                event,
                ErrorCode.TARGET_NOT_REVERSIBLE,
                f"Event {event.target_event_id!r} has no ledger entries to reverse",
            )

        entry_ids: list[str] = []
        for original in target_entries:
            reversed_entry = self._append_entry(
                source_event_id=event.event_id,
                account_id=account.account_id,
                kind=EntryKind.REVERSAL,
                signed_amount=-original.signed_amount,
                processing_day=event.processing_day,
                value_date=event.value_date,
                note=f"Reversal of {event.target_event_id} ({original.entry_id})",
                instalment_index=original.instalment_index,
                instalment_count=original.instalment_count,
            )
            entry_ids.append(reversed_entry.entry_id)

        self._reversed_event_ids.add(event.target_event_id)
        return self._accept(event, tuple(entry_ids))

    # --- Explicit authorization lifecycle transitions ---

    def expire_authorization(
        self, auth_id: str, *, processing_day: int, value_date: int
    ) -> AuthorizationView:
        return self._release_authorization(
            auth_id,
            target_status=AuthorizationStatus.EXPIRED,
            processing_day=processing_day,
            value_date=value_date,
        )

    def cancel_authorization(
        self, auth_id: str, *, processing_day: int, value_date: int
    ) -> AuthorizationView:
        return self._release_authorization(
            auth_id,
            target_status=AuthorizationStatus.CANCELLED,
            processing_day=processing_day,
            value_date=value_date,
        )

    def _release_authorization(
        self,
        auth_id: str,
        *,
        target_status: AuthorizationStatus,
        processing_day: int,
        value_date: int,
    ) -> AuthorizationView:
        view = self.authorization_view(auth_id)
        if view is None:
            raise ValueError(f"Unknown authorization {auth_id!r}")
        if view.status is not AuthorizationStatus.ACTIVE:
            raise ValueError(
                f"Cannot transition {auth_id!r} from {view.status.value} to {target_status.value}"
            )
        if processing_day < 1 or processing_day < self._current_day:
            raise ValueError(
                f"Processing day {processing_day} is invalid "
                f"(current day is {self._current_day})"
            )
        if processing_day in self._closed_days:
            raise ValueError(f"Processing day {processing_day} is already closed")
        if value_date < 1 or value_date > processing_day:
            raise ValueError(
                f"Value date Day {value_date} must be between Day 1 and Day {processing_day}"
            )
        self._current_day = processing_day
        self._append_auth_transition(
            auth_id=view.auth_id,
            account_id=view.account_id,
            status=target_status,
            hold_amount=view.hold_amount,
            processing_day=processing_day,
            value_date=value_date,
            note=f"Authorization {target_status.value.lower()}",
        )
        updated = self.authorization_view(auth_id)
        assert updated is not None
        return updated

    # --- End-of-day processing ---

    def close_day(self, day: int) -> DaySnapshot:
        """Assess overdraft fees across value dates 1..day and capitalize on Day 6."""
        if day < 1 or day < self._current_day:
            raise ValueError(
                f"Cannot close Day {day} (current day is {self._current_day})"
            )
        if day in self._closed_days:
            raise ValueError(f"Day {day} is already closed")

        self._current_day = day
        fees_by_account: dict[str, list[LedgerEntry]] = {
            account_id: [] for account_id in self._accounts
        }

        # Chronological value-date sweep ensures late-arriving backdated entries
        # and fee cascades are evaluated strictly in value-date order while
        # guaranteeing at most one fee per (account, value_date).
        for eval_day in range(1, day + 1):
            for account_id, account in self._accounts.items():
                fee_amount = self.overdraft_fees.get(account.currency)
                if fee_amount is None:
                    continue
                key = (account_id, eval_day)
                if key in self._assessed_fee_keys:
                    continue
                closing = self.ledger_balance(account_id, as_of_value_date=eval_day)
                if closing.is_negative:
                    fee_entry = self._append_entry(
                        source_event_id=None,
                        account_id=account_id,
                        kind=EntryKind.OVERDRAFT_FEE,
                        signed_amount=-fee_amount,
                        processing_day=day,
                        value_date=eval_day,
                        note=f"Overdraft fee for Day {eval_day} (assessed end of Day {day})",
                    )
                    self._assessed_fee_keys.add(key)
                    fees_by_account[account_id].append(fee_entry)

        account_snapshots: list[AccountDaySnapshot] = []
        for account_id, account in self._accounts.items():
            pre_interest_balance = self.ledger_balance(account_id, as_of_value_date=day)
            schedule = self.compute_interest_schedule(account_id, through_day=day)
            capitalized_today: Money | None = None

            if day == self.capitalization_day:
                total_interest_minor = sum(item.allocated_minor for item in schedule)
                total_interest = Money.from_minor(total_interest_minor, account.currency)
                if total_interest.is_positive:
                    self._append_entry(
                        source_event_id=None,
                        account_id=account_id,
                        kind=EntryKind.INTEREST_CAPITALIZATION,
                        signed_amount=total_interest,
                        processing_day=day,
                        value_date=day,
                        note=f"Capitalized daily interest (Days 1-{day})",
                    )
                    capitalized_today = total_interest
                else:
                    capitalized_today = Money.zero(account.currency)

            closing_balance = self.ledger_balance(account_id, as_of_value_date=day)
            holds = self.active_holds_total(account_id)
            total_fees = sum(
                (
                    -entry.signed_amount
                    for entry in self._entries
                    if entry.account_id == account_id
                    and entry.kind is EntryKind.OVERDRAFT_FEE
                ),
                Money.zero(account.currency),
            )
            historical = tuple(
                (d, self.ledger_balance(account_id, as_of_value_date=d))
                for d in range(1, day + 1)
            )

            account_snapshots.append(
                AccountDaySnapshot(
                    account_id=account_id,
                    currency=account.currency,
                    closing_ledger_balance=closing_balance,
                    closing_ledger_balance_pre_interest=pre_interest_balance,
                    active_holds_total=holds,
                    available_balance=closing_balance - holds,
                    fees_assessed_today=tuple(fees_by_account[account_id]),
                    total_fees_to_date=total_fees,
                    authorizations=self.authorizations_for_account(account_id),
                    interest_capitalized_today=capitalized_today,
                    interest_schedule=schedule,
                    historical_closing_balances=historical,
                )
            )

        self._closed_days.add(day)
        outcomes_today = tuple(
            outcome for outcome in self._outcomes if outcome.event.processing_day == day
        )
        errors_today = tuple(
            error for error in self._errors if error.processing_day == day
        )
        snapshot = DaySnapshot(
            day=day,
            outcomes_processed=outcomes_today,
            errors_today=errors_today,
            accounts=tuple(account_snapshots),
        )
        self._snapshots.append(snapshot)
        return snapshot

    # --- Internal helpers ---

    def _require_account(self, account_id: str) -> AccountConfig:
        if account_id not in self._accounts:
            raise KeyError(f"Unknown account {account_id!r}")
        return self._accounts[account_id]

    def _validate_amount(
        self, event: LedgerEvent, account: AccountConfig
    ) -> EventOutcome | None:
        if event.amount is None or not event.amount.is_positive:
            return self._reject(
                event,
                ErrorCode.NON_POSITIVE_AMOUNT,
                f"Amount must be positive, got {event.amount}",
            )
        if event.amount.currency is not account.currency:
            return self._reject(
                event,
                ErrorCode.CURRENCY_MISMATCH,
                f"Event currency {event.amount.currency.code} does not match "
                f"account {account.account_id} currency {account.currency.code}",
            )
        return None

    def _append_entry(
        self,
        *,
        source_event_id: str | None,
        account_id: str,
        kind: EntryKind,
        signed_amount: Money,
        processing_day: int,
        value_date: int,
        note: str = "",
        instalment_index: int | None = None,
        instalment_count: int | None = None,
    ) -> LedgerEntry:
        seq = self._next_entry_seq
        self._next_entry_seq += 1
        entry = LedgerEntry(
            entry_id=f"L{seq:04d}",
            source_event_id=source_event_id,
            sequence=seq,
            account_id=account_id,
            kind=kind,
            signed_amount=signed_amount,
            processing_day=processing_day,
            value_date=value_date,
            note=note,
            instalment_index=instalment_index,
            instalment_count=instalment_count,
        )
        self._entries.append(entry)
        return entry

    def _append_auth_transition(
        self,
        *,
        auth_id: str,
        account_id: str,
        status: AuthorizationStatus,
        hold_amount: Money,
        processing_day: int,
        value_date: int,
        source_event_id: str | None = None,
        settled_amount: Money | None = None,
        note: str = "",
    ) -> AuthorizationTransition:
        seq = self._next_auth_seq
        self._next_auth_seq += 1
        transition = AuthorizationTransition(
            auth_id=auth_id,
            account_id=account_id,
            sequence=seq,
            status=status,
            hold_amount=hold_amount,
            processing_day=processing_day,
            value_date=value_date,
            source_event_id=source_event_id,
            settled_amount=settled_amount,
            note=note,
        )
        self._auth_transitions.append(transition)
        return transition

    def _accept(self, event: LedgerEvent, entry_ids: tuple[str, ...]) -> EventOutcome:
        outcome = EventOutcome(
            event=event,
            status=EventStatus.ACCEPTED,
            entry_ids=entry_ids,
            error=None,
        )
        self._outcomes.append(outcome)
        self._outcomes_by_event_id[event.event_id] = outcome
        return outcome

    def _reject(
        self, event: LedgerEvent, code: ErrorCode, message: str
    ) -> EventOutcome:
        error = EventError(
            event_id=event.event_id,
            processing_day=event.processing_day,
            code=code,
            message=message,
        )
        self._errors.append(error)
        outcome = EventOutcome(
            event=event,
            status=EventStatus.REJECTED,
            entry_ids=(),
            error=error,
        )
        self._outcomes.append(outcome)
        self._outcomes_by_event_id[event.event_id] = outcome
        return outcome

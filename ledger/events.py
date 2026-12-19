"""Immutable domain types for ledger events, entries, holds, errors, and snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from fractions import Fraction

from ledger.money import Currency, Money


class EventType(Enum):
    CREDIT = "CREDIT"
    DEBIT = "DEBIT"
    AUTHORIZATION = "AUTHORIZATION"
    SETTLEMENT = "SETTLEMENT"
    REVERSAL = "REVERSAL"


class EntryKind(Enum):
    CREDIT = "CREDIT"
    DEBIT = "DEBIT"
    REVERSAL = "REVERSAL"
    OVERDRAFT_FEE = "OVERDRAFT_FEE"
    INTEREST_CAPITALIZATION = "INTEREST_CAPITALIZATION"


class AuthorizationStatus(Enum):
    ACTIVE = "ACTIVE"
    SETTLED = "SETTLED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class EventStatus(Enum):
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"


class ErrorCode(Enum):
    ACCOUNT_ALREADY_EXISTS = "ACCOUNT_ALREADY_EXISTS"
    UNKNOWN_ACCOUNT = "UNKNOWN_ACCOUNT"
    CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
    NON_POSITIVE_AMOUNT = "NON_POSITIVE_AMOUNT"
    DUPLICATE_EVENT_ID = "DUPLICATE_EVENT_ID"
    DUPLICATE_AUTH_ID = "DUPLICATE_AUTH_ID"
    INVALID_VALUE_DATE = "INVALID_VALUE_DATE"
    INVALID_PROCESSING_DAY = "INVALID_PROCESSING_DAY"
    INVALID_INSTALMENT_COUNT = "INVALID_INSTALMENT_COUNT"
    INSUFFICIENT_AVAILABLE_BALANCE = "INSUFFICIENT_AVAILABLE_BALANCE"
    MISSING_AUTHORIZATION_ID = "MISSING_AUTHORIZATION_ID"
    UNKNOWN_AUTHORIZATION = "UNKNOWN_AUTHORIZATION"
    AUTHORIZATION_NOT_ACTIVE = "AUTHORIZATION_NOT_ACTIVE"
    AUTHORIZATION_ACCOUNT_MISMATCH = "AUTHORIZATION_ACCOUNT_MISMATCH"
    SETTLEMENT_EXCEEDS_HOLD = "SETTLEMENT_EXCEEDS_HOLD"
    MISSING_REVERSAL_TARGET = "MISSING_REVERSAL_TARGET"
    UNKNOWN_REVERSAL_TARGET = "UNKNOWN_REVERSAL_TARGET"
    TARGET_NOT_REVERSIBLE = "TARGET_NOT_REVERSIBLE"
    ALREADY_REVERSED = "ALREADY_REVERSED"
    REVERSAL_ACCOUNT_MISMATCH = "REVERSAL_ACCOUNT_MISMATCH"


@dataclass(frozen=True, slots=True)
class AccountConfig:
    account_id: str
    currency: Currency
    opening_balance: Money

    def __post_init__(self) -> None:
        if self.opening_balance.currency is not self.currency:
            raise ValueError(
                f"Opening balance currency {self.opening_balance.currency.code} "
                f"does not match account currency {self.currency.code}"
            )


@dataclass(frozen=True, slots=True)
class LedgerEvent:
    event_id: str
    processing_day: int
    value_date: int
    event_type: EventType
    account_id: str
    amount: Money | None = None
    auth_id: str | None = None
    target_event_id: str | None = None
    instalments: int = 1
    description: str = ""


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    entry_id: str
    source_event_id: str | None
    sequence: int
    account_id: str
    kind: EntryKind
    signed_amount: Money
    processing_day: int
    value_date: int
    note: str = ""
    instalment_index: int | None = None
    instalment_count: int | None = None


@dataclass(frozen=True, slots=True)
class AuthorizationTransition:
    """Append-only state transition for an authorization hold."""

    auth_id: str
    account_id: str
    sequence: int
    status: AuthorizationStatus
    hold_amount: Money
    processing_day: int
    value_date: int
    source_event_id: str | None = None
    settled_amount: Money | None = None
    note: str = ""


@dataclass(frozen=True, slots=True)
class AuthorizationView:
    """Derived snapshot of an authorization reconstructed from its transitions."""

    auth_id: str
    account_id: str
    hold_amount: Money
    created_day: int
    value_date: int
    status: AuthorizationStatus
    settled_amount: Money | None
    last_transition_day: int


@dataclass(frozen=True, slots=True)
class EventError:
    event_id: str
    processing_day: int
    code: ErrorCode
    message: str


@dataclass(frozen=True, slots=True)
class EventOutcome:
    event: LedgerEvent
    status: EventStatus
    entry_ids: tuple[str, ...]
    error: EventError | None


@dataclass(frozen=True, slots=True)
class DailyInterestAccrual:
    day: int
    closing_balance: Money
    exact_minor: Fraction
    allocated_minor: int
    allocated_amount: Money


@dataclass(frozen=True, slots=True)
class AccountDaySnapshot:
    account_id: str
    currency: Currency
    closing_ledger_balance: Money
    closing_ledger_balance_pre_interest: Money
    active_holds_total: Money
    available_balance: Money
    fees_assessed_today: tuple[LedgerEntry, ...]
    total_fees_to_date: Money
    authorizations: tuple[AuthorizationView, ...]
    interest_capitalized_today: Money | None
    interest_schedule: tuple[DailyInterestAccrual, ...]
    historical_closing_balances: tuple[tuple[int, Money], ...]


@dataclass(frozen=True, slots=True)
class DaySnapshot:
    day: int
    outcomes_processed: tuple[EventOutcome, ...]
    errors_today: tuple[EventError, ...]
    accounts: tuple[AccountDaySnapshot, ...]

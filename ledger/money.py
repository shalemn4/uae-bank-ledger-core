"""Exact minor-unit monetary arithmetic and deterministic rounding helpers."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum
from fractions import Fraction


class CurrencyMismatchError(ValueError):
    """Raised when combining monetary values in different currencies."""


class Currency(Enum):
    """Supported currencies and their ISO-4217 minor-unit exponents."""

    AED = ("AED", 2)
    BHD = ("BHD", 3)

    def __init__(self, code: str, decimals: int) -> None:
        self.code = code
        self.decimals = decimals
        self.scale = 10**decimals


@dataclass(frozen=True, slots=True)
class Money:
    """Immutable monetary value stored as exact integer minor units."""

    minor: int
    currency: Currency

    def __post_init__(self) -> None:
        if isinstance(self.minor, bool) or not isinstance(self.minor, int):
            raise TypeError(f"Money.minor must be int, got {type(self.minor).__name__}")
        if not isinstance(self.currency, Currency):
            raise TypeError(
                f"Money.currency must be Currency, got {type(self.currency).__name__}"
            )

    @classmethod
    def zero(cls, currency: Currency) -> Money:
        return cls(0, currency)

    @classmethod
    def from_minor(cls, minor: int, currency: Currency) -> Money:
        return cls(minor, currency)

    @classmethod
    def of(cls, amount: str | int | Decimal, currency: Currency) -> Money:
        """Construct Money from an exact decimal representation, rejecting float."""
        if isinstance(amount, float):
            raise TypeError("Binary float is disallowed for monetary amounts")
        if isinstance(amount, bool):
            raise TypeError("bool is not a valid monetary amount")
        try:
            dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
        except InvalidOperation as exc:
            raise ValueError(f"Invalid monetary amount: {amount!r}") from exc
        if not dec.is_finite():
            raise ValueError(f"Monetary amount must be finite, got {amount!r}")

        scaled = dec * currency.scale
        if scaled != scaled.to_integral_value():
            raise ValueError(
                f"Amount {amount!r} exceeds {currency.code} precision "
                f"({currency.decimals} decimal places)"
            )
        return cls(int(scaled), currency)

    def _check_currency(self, other: Money) -> None:
        if self.currency is not other.currency:
            raise CurrencyMismatchError(
                f"Cannot combine {self.currency.code} with {other.currency.code}"
            )

    def __add__(self, other: Money) -> Money:
        self._check_currency(other)
        return Money(self.minor + other.minor, self.currency)

    def __sub__(self, other: Money) -> Money:
        self._check_currency(other)
        return Money(self.minor - other.minor, self.currency)

    def __neg__(self) -> Money:
        return Money(-self.minor, self.currency)

    def __abs__(self) -> Money:
        return Money(abs(self.minor), self.currency)

    def __lt__(self, other: Money) -> bool:
        self._check_currency(other)
        return self.minor < other.minor

    def __le__(self, other: Money) -> bool:
        self._check_currency(other)
        return self.minor <= other.minor

    def __gt__(self, other: Money) -> bool:
        self._check_currency(other)
        return self.minor > other.minor

    def __ge__(self, other: Money) -> bool:
        self._check_currency(other)
        return self.minor >= other.minor

    @property
    def is_negative(self) -> bool:
        return self.minor < 0

    @property
    def is_positive(self) -> bool:
        return self.minor > 0

    @property
    def is_zero(self) -> bool:
        return self.minor == 0

    def split_equal(self, parts: int) -> tuple[Money, ...]:
        """Split into `parts` instalments that sum exactly to `self`.

        Uses floor division toward zero on magnitude with any remainder units
        assigned one-per-instalment starting at the first instalment.
        """
        if isinstance(parts, bool) or not isinstance(parts, int) or parts <= 0:
            raise ValueError(f"parts must be a positive integer, got {parts!r}")

        sign = -1 if self.minor < 0 else 1
        quotient, remainder = divmod(abs(self.minor), parts)
        return tuple(
            Money(sign * (quotient + (1 if idx < remainder else 0)), self.currency)
            for idx in range(parts)
        )

    def format_amount(self) -> str:
        """Format the numeric portion with thousands separators and exact scale."""
        sign = "-" if self.minor < 0 else ""
        whole, frac = divmod(abs(self.minor), self.currency.scale)
        return f"{sign}{whole:,}.{frac:0{self.currency.decimals}d}"

    def format(self) -> str:
        return f"{self.currency.code} {self.format_amount()}"

    def __str__(self) -> str:
        return self.format()


def round_half_up(value: Fraction) -> int:
    """Round an exact rational value to the nearest integer (half away from zero)."""
    sign = -1 if value < 0 else 1
    num = abs(value.numerator)
    den = value.denominator
    quotient, remainder = divmod(num, den)
    if 2 * remainder >= den:
        quotient += 1
    return sign * quotient


def allocate_largest_remainder(
    exact_values: Sequence[Fraction], target_total: int
) -> list[int]:
    """Allocate `target_total` integer units across `exact_values` via Hamilton's method.

    Each item receives at least floor(exact_value). The remaining units needed to
    match `target_total` are assigned +1 each to items ranked by largest fractional
    part, breaking ties deterministically by earliest index.
    """
    if not exact_values:
        if target_total != 0:
            raise ValueError(
                f"Cannot allocate non-zero total {target_total} across zero items"
            )
        return []

    floors: list[int] = []
    remainders: list[tuple[Fraction, int]] = []
    for idx, value in enumerate(exact_values):
        fl = value.numerator // value.denominator
        floors.append(fl)
        remainders.append((value - fl, idx))

    units_to_distribute = target_total - sum(floors)
    eligible_count = sum(1 for frac, _ in remainders if frac > 0)
    if units_to_distribute < 0 or units_to_distribute > len(exact_values):
        raise ValueError(
            f"target_total={target_total} is out of feasible allocation bounds "
            f"[{sum(floors)}, {sum(floors) + len(exact_values)}]"
        )
    if units_to_distribute > eligible_count:
        raise ValueError(
            f"target_total={target_total} requires assigning remainders to zero-fraction items"
        )

    ranked = sorted(remainders, key=lambda item: (-item[0], item[1]))
    result = list(floors)
    for _, idx in ranked[:units_to_distribute]:
        result[idx] += 1
    return result

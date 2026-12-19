"""Unit tests for exact minor-unit monetary arithmetic and rounding helpers."""

from __future__ import annotations

import unittest
from decimal import Decimal
from fractions import Fraction

from ledger.money import (
    Currency,
    CurrencyMismatchError,
    Money,
    allocate_largest_remainder,
    round_half_up,
)


class MoneyTests(unittest.TestCase):
    def test_currency_scales_and_formatting(self) -> None:
        self.assertEqual(Money.of("1200.00", Currency.AED).format(), "AED 1,200.00")
        self.assertEqual(Money.of("-370.00", Currency.AED).format(), "AED -370.00")
        self.assertEqual(Money.of("10.000", Currency.BHD).format(), "BHD 10.000")
        self.assertEqual(Money.of("3.334", Currency.BHD).minor, 3334)

    def test_rejects_binary_float_and_bool(self) -> None:
        with self.assertRaises(TypeError):
            Money.of(10.5, Currency.AED)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            Money.of(True, Currency.AED)  # type: ignore[arg-type]

    def test_rejects_excess_precision_and_non_finite_values(self) -> None:
        with self.assertRaises(ValueError):
            Money.of("1.234", Currency.AED)
        with self.assertRaises(ValueError):
            Money.of("1.2345", Currency.BHD)
        with self.assertRaises(ValueError):
            Money.of(Decimal("NaN"), Currency.AED)
        with self.assertRaises(ValueError):
            Money.of(Decimal("Infinity"), Currency.BHD)

    def test_classic_decimal_addition_has_zero_drift(self) -> None:
        total = Money.of("0.10", Currency.AED) + Money.of("0.20", Currency.AED)
        self.assertEqual(total, Money.of("0.30", Currency.AED))

    def test_currency_mismatch_is_rejected(self) -> None:
        aed = Money.of("1.00", Currency.AED)
        bhd = Money.of("1.000", Currency.BHD)
        with self.assertRaises(CurrencyMismatchError):
            _ = aed + bhd
        with self.assertRaises(CurrencyMismatchError):
            _ = aed - bhd
        with self.assertRaises(CurrencyMismatchError):
            _ = aed < bhd

    def test_bhd_three_equal_instalments_conserve_exact_total(self) -> None:
        parts = Money.of("10.000", Currency.BHD).split_equal(3)
        self.assertEqual(
            parts,
            (
                Money.of("3.334", Currency.BHD),
                Money.of("3.333", Currency.BHD),
                Money.of("3.333", Currency.BHD),
            ),
        )
        self.assertEqual(
            sum(parts, Money.zero(Currency.BHD)),
            Money.of("10.000", Currency.BHD),
        )

    def test_negative_split_preserves_sign_and_sum(self) -> None:
        parts = Money.of("-1.00", Currency.AED).split_equal(3)
        self.assertEqual(
            parts,
            (
                Money.of("-0.34", Currency.AED),
                Money.of("-0.33", Currency.AED),
                Money.of("-0.33", Currency.AED),
            ),
        )
        self.assertEqual(
            sum(parts, Money.zero(Currency.AED)),
            Money.of("-1.00", Currency.AED),
        )

    def test_split_rejects_non_positive_parts(self) -> None:
        with self.assertRaises(ValueError):
            Money.of("10.00", Currency.AED).split_equal(0)
        with self.assertRaises(ValueError):
            Money.of("10.00", Currency.AED).split_equal(-2)


class RoundingAllocationTests(unittest.TestCase):
    def test_round_half_up_exact_rationals(self) -> None:
        self.assertEqual(round_half_up(Fraction(5, 2)), 3)
        self.assertEqual(round_half_up(Fraction(3, 2)), 2)
        self.assertEqual(round_half_up(Fraction(49, 100)), 0)
        self.assertEqual(round_half_up(Fraction(50, 100)), 1)
        self.assertEqual(round_half_up(Fraction(-5, 2)), -3)

    def test_largest_remainder_matches_acc001_interest_profile(self) -> None:
        exact = [
            Fraction(10, 1),
            Fraction(9, 1),
            Fraction(25, 1),
            Fraction(166, 10),
            Fraction(156, 10),
            Fraction(156, 10),
        ]
        target = round_half_up(sum(exact, Fraction(0)))
        self.assertEqual(target, 92)
        allocated = allocate_largest_remainder(exact, target)
        self.assertEqual(allocated, [10, 9, 25, 17, 16, 15])
        self.assertEqual(sum(allocated), target)

    def test_largest_remainder_rejects_infeasible_target(self) -> None:
        exact = [Fraction(10, 1), Fraction(10, 1)]
        with self.assertRaises(ValueError):
            allocate_largest_remainder(exact, 21)
        with self.assertRaises(ValueError):
            allocate_largest_remainder(exact, 19)

    def test_largest_remainder_handles_empty_input(self) -> None:
        self.assertEqual(allocate_largest_remainder([], 0), [])
        with self.assertRaises(ValueError):
            allocate_largest_remainder([], 1)


if __name__ == "__main__":
    unittest.main()

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from munshi.domain.money import CurrencyMismatchError, Money, total

amounts = st.integers(min_value=-(10**15), max_value=10**15)


class TestParse:
    @pytest.mark.parametrize(
        ("text", "minor"),
        [
            ("1,23,456.78", 12345678),
            ("Rs. 500", 50000),
            ("Rs.500.5", 50050),
            ("INR 1,000.00", 100000),
            ("₹ 0.01", 1),
            ("-250", -25000),
            ("-₹1,000.50", -100050),
            ("Rs. -40", -4000),
            (".50", 50),
        ],
    )
    def test_strings(self, text: str, minor: int) -> None:
        assert Money.parse(text) == Money(minor)

    def test_decimal_and_int(self) -> None:
        assert Money.parse(Decimal("12.5")) == Money(1250)
        assert Money.parse(7) == Money(700)

    @pytest.mark.parametrize(
        "bad", ["", "-", "abc", "1.2.3", "12,34x", "NaN", "Infinity", "--5", "-₹-5"]
    )
    def test_rejects_garbage(self, bad: str) -> None:
        with pytest.raises(ValueError):
            Money.parse(bad)

    def test_rejects_excess_precision(self) -> None:
        with pytest.raises(ValueError, match="precision"):
            Money.parse("10.005")

    def test_rejects_float(self) -> None:
        with pytest.raises(TypeError):
            Money.parse(0.1)  # type: ignore[arg-type]

    def test_rejects_float_minor(self) -> None:
        with pytest.raises(TypeError):
            Money(1.5)  # type: ignore[arg-type]

    def test_unknown_currency(self) -> None:
        with pytest.raises(ValueError, match="unsupported currency"):
            Money(100, "XYZ")

    def test_zero_exponent_currency(self) -> None:
        assert Money.parse("150", "JPY") == Money(150, "JPY")
        with pytest.raises(ValueError):
            Money.parse("1.5", "JPY")


class TestArithmetic:
    def test_mixed_currency_rejected(self) -> None:
        with pytest.raises(CurrencyMismatchError):
            Money(1, "INR") + Money(1, "USD")
        with pytest.raises(CurrencyMismatchError):
            _ = Money(1, "INR") < Money(1, "USD")

    def test_multiply_only_by_int(self) -> None:
        assert Money(250) * 3 == Money(750)
        assert 3 * Money(250) == Money(750)
        with pytest.raises(TypeError):
            Money(250) * 1.5  # type: ignore[operator]

    def test_total(self) -> None:
        assert total([]) == Money(0)
        assert total([Money(100), Money(-30), Money(5)]) == Money(75)

    @given(amounts, amounts, amounts)
    def test_addition_associative(self, a: int, b: int, c: int) -> None:
        x, y, z = Money(a), Money(b), Money(c)
        assert (x + y) + z == x + (y + z)
        assert x - y + y == x


class TestAllocate:
    def test_three_way_split_of_100_paise(self) -> None:
        assert Money(100).allocate([1, 1, 1]) == [Money(34), Money(33), Money(33)]

    def test_ownership_shares_in_basis_points(self) -> None:
        assert Money(100001).allocate([5000, 5000]) == [Money(50001), Money(50000)]

    def test_negative_amount(self) -> None:
        assert Money(-100).allocate([1, 2]) == [Money(-33), Money(-67)]

    @pytest.mark.parametrize("weights", [[], [0, 0], [-1, 2]])
    def test_invalid_weights(self, weights: list[int]) -> None:
        with pytest.raises(ValueError):
            Money(100).allocate(weights)

    @given(amounts, st.lists(st.integers(min_value=0, max_value=10_000), min_size=1, max_size=8))
    def test_parts_always_sum_exactly(self, amount: int, weights: list[int]) -> None:
        if sum(weights) == 0:
            return
        parts = Money(amount).allocate(weights)
        assert total(parts) == Money(amount)
        assert len(parts) == len(weights)
        for part, weight in zip(parts, weights, strict=True):
            if weight == 0:
                assert part == Money(0)


class TestFormat:
    @pytest.mark.parametrize(
        ("minor", "text"),
        [
            (0, "₹0.00"),
            (5, "₹0.05"),
            (99999, "₹999.99"),
            (100000, "₹1,000.00"),
            (12345678, "₹1,23,456.78"),
            (1234567890, "₹1,23,45,678.90"),
            (-5000000, "-₹50,000.00"),
        ],
    )
    def test_indian_grouping(self, minor: int, text: str) -> None:
        assert Money(minor).format() == text

    def test_other_currency(self) -> None:
        assert Money(123456, "USD").format() == "$1,234.56"
        assert Money(123456, "CHF").format() == "CHF 1,234.56"  # no well-known symbol

    @given(amounts)
    def test_format_parse_roundtrip(self, minor: int) -> None:
        assert Money.parse(Money(minor).format()) == Money(minor)

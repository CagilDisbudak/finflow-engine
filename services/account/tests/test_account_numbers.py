"""Account number format and mod-97 check digits (pure unit + property-based tests).

Hesap numarası biçimi ve mod-97 kontrol basamakları (birim ve özellik tabanlı testler).
"""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from accounts import account_numbers as an

bbans = st.text(alphabet="0123456789", min_size=16, max_size=16)


def test_known_vector() -> None:
    # 0…0 + "FF00" → 151500 mod 97 = 83 → check digits 98 − 83 = 15
    assert an.check_digits("0" * 16) == "15"
    assert an.is_valid("FF150000000000000000")
    assert not an.is_valid("FF160000000000000000")


def test_generated_numbers_have_expected_shape() -> None:
    for _ in range(200):
        number = an.generate_account_number()
        assert len(number) == an.LENGTH == 20
        assert number.startswith("FF") and number[2:].isdigit()
        assert an.is_valid(number)


def test_format_grouped_and_normalize_round_trip() -> None:
    number = "FF150000000000000000"
    grouped = an.format_grouped(number)
    assert grouped == "FF15 0000 0000 0000 0000"
    assert an.normalize(grouped) == number
    assert an.normalize(" ff15-0000 0000 0000 0000 ") == number
    assert an.is_valid(grouped)


def test_invalid_inputs() -> None:
    for value in (None, "", "FF15", "XX150000000000000000", "FF15000000000000000A", "FF1500000000000000000"):
        assert not an.is_valid(value)


@given(bbans)
def test_every_generated_check_is_valid(bban: str) -> None:
    assert an.is_valid(f"FF{an.check_digits(bban)}{bban}")


@given(bbans, st.integers(min_value=2, max_value=19), st.integers(min_value=1, max_value=9))
def test_single_digit_errors_are_detected(bban: str, position: int, delta: int) -> None:
    number = f"FF{an.check_digits(bban)}{bban}"
    corrupted_digit = str((int(number[position]) + delta) % 10)
    corrupted = number[:position] + corrupted_digit + number[position + 1 :]
    assert not an.is_valid(corrupted)


@given(bbans, st.integers(min_value=2, max_value=18))
def test_adjacent_transpositions_are_detected(bban: str, position: int) -> None:
    number = f"FF{an.check_digits(bban)}{bban}"
    a, b = number[position], number[position + 1]
    if a == b:
        return
    swapped = number[:position] + b + a + number[position + 2 :]
    assert not an.is_valid(swapped)

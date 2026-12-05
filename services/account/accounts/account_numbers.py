"""Synthetic account numbers with ISO 7064 mod-97 check digits (IBAN-style).

ISO 7064 mod-97 kontrol basamaklı sentetik hesap numaraları (IBAN benzeri).

Format: ``"FF"`` (fake country code, never a real IBAN country) + 2 check digits + 16 random digits,
20 characters in total, e.g. ``FF83 1234 5678 9012 3456`` when displayed in groups of four.
Biçim: ``"FF"`` (gerçek olmayan ülke kodu) + 2 kontrol basamağı + 16 rastgele rakam = 20 karakter.

Check digits are computed exactly like an IBAN: move the first four characters to the end, replace
letters by numbers (A=10 … Z=35) and require ``number mod 97 == 1``. This detects every single-character
error and every transposition of two adjacent characters.
Kontrol basamakları IBAN ile aynı şekilde hesaplanır; tek karakter hatalarını ve komşu karakterlerin yer
değiştirmesini her zaman yakalar.
"""

from __future__ import annotations

import re
import secrets

PREFIX = "FF"
RANDOM_DIGITS = 16
LENGTH = len(PREFIX) + 2 + RANDOM_DIGITS
_PATTERN = re.compile(rf"^{PREFIX}\d{{{2 + RANDOM_DIGITS}}}$")


def _numeric(text: str) -> int:
    """Letters → two-digit numbers (A=10 … Z=35), digits unchanged. / Harfleri sayıya çevirir."""
    return int("".join(str(int(ch, 36)) for ch in text))


def check_digits(bban: str, prefix: str = PREFIX) -> str:
    """Compute the two mod-97 check digits for ``prefix`` + ``bban``. / Kontrol basamaklarını hesaplar."""
    remainder = _numeric(f"{bban}{prefix}00") % 97
    return f"{98 - remainder:02d}"


def generate_account_number() -> str:
    """Generate a new random, valid account number (uniqueness is enforced by the database).

    Yeni, geçerli ve rastgele bir hesap numarası üretir (benzersizlik veritabanı tarafından sağlanır).
    """
    bban = f"{secrets.randbelow(10**RANDOM_DIGITS):0{RANDOM_DIGITS}d}"
    return f"{PREFIX}{check_digits(bban)}{bban}"


def normalize(raw: str | None) -> str:
    """Remove spaces/hyphens and upper-case. / Boşluk ve tireleri kaldırır, büyük harfe çevirir."""
    return re.sub(r"[\s-]", "", raw or "").upper()


def is_valid(raw: str | None) -> bool:
    """True when the number has the FinFlow format and a correct check. / Biçim ve kontrol doğrulaması."""
    number = normalize(raw)
    if not _PATTERN.match(number):
        return False
    return _numeric(number[4:] + number[:4]) % 97 == 1


def format_grouped(number: str) -> str:
    """Display form in groups of four: ``FF83 1234 5678 9012 3456``. / Dörtlü gruplar halinde gösterim."""
    compact = normalize(number)
    return " ".join(compact[i : i + 4] for i in range(0, len(compact), 4))

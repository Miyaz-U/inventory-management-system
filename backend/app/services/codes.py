"""SKU and EAN-13 barcode helpers."""

import re


def ean13_check_digit(first12: str) -> str:
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(first12))
    return str((10 - total % 10) % 10)


def make_ean13(seq: int, prefix: str = "200") -> str:
    """Internal in-store EAN-13 (prefix 200-299)."""
    body = f"{prefix}{seq:09d}"
    if len(body) != 12:
        raise ValueError("sequence too large for EAN-13")
    return body + ean13_check_digit(body)


def is_valid_ean13(code: str) -> bool:
    return bool(re.fullmatch(r"\d{13}", code)) and ean13_check_digit(code[:12]) == code[12]


def _part(text: str, n: int) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())[:n] or "X"


def make_sku(style_code: str, color: str, size: str) -> str:
    return f"{_part(style_code, 20)}-{_part(color, 3)}-{_part(size, 6)}"

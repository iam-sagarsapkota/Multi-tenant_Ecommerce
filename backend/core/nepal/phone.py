import re

# Nepali mobile numbers: 10 digits starting 96/97/98 (NTC, Ncell, SmartCell).
# shortcut: landlines (e.g. 01-4XXXXXX) are rejected; add them if merchants ask for it.
_MOBILE = re.compile(r"^9[678]\d{8}$")


def normalize_phone(raw: str) -> str:
    """Accept 98XXXXXXXX, +977-98XXXXXXXX, 00977 98XXXXXXXX (spaces/dashes ok); return E.164.

    Raises ValueError for anything that is not a Nepali mobile number (PRD §7.2).
    """
    digits = re.sub(r"[\s\-()]", "", raw)
    if digits.startswith("+977"):
        digits = digits[4:]
    elif digits.startswith("00977"):
        digits = digits[5:]
    elif digits.startswith("977") and len(digits) == 13:
        digits = digits[3:]
    if not _MOBILE.match(digits):
        raise ValueError("Enter a Nepali mobile number like 98XXXXXXXX.")
    return f"+977{digits}"

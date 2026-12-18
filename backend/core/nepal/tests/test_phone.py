import pytest

from core.nepal.phone import normalize_phone


@pytest.mark.parametrize(
    "raw",
    [
        "9812345678",
        "+977-9812345678",
        "+977 981 234 5678",
        "009779812345678",
        "9779812345678",
        "(+977) 9812345678",
    ],
)
def test_accepted_formats_normalise_to_e164(raw):
    assert normalize_phone(raw) == "+9779812345678"


@pytest.mark.parametrize(
    "raw", ["", "981234567", "98123456789", "9512345678", "+9199812345678", "01-4123456", "98abc45678"]
)
def test_rejects_non_nepali_mobile_numbers(raw):
    with pytest.raises(ValueError):
        normalize_phone(raw)

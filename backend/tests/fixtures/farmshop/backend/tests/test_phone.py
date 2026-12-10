from app.utils.phone import normalize_phone


def test_normalize_phone_adds_country_code() -> None:
    assert normalize_phone("0712345678") == "+254712345678"

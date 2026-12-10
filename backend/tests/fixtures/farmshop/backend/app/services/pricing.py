from app.services import discounts

BASE_PRICE_PER_KG = 42.0


def quote(kilograms: float) -> float:
    return round(kilograms * BASE_PRICE_PER_KG * (1 - discounts.discount_for(kilograms)), 2)


def base_price() -> float:
    return BASE_PRICE_PER_KG

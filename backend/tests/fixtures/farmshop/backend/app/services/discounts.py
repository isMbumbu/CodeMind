from app.services import pricing


def discount_for(kilograms: float) -> float:
    # Circular import with pricing: discounts depend on the base price.
    if kilograms * pricing.base_price() > 10_000:
        return 0.1
    return 0.0

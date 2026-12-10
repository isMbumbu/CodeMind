from fastapi import APIRouter

from app.services.pricing import quote

router = APIRouter()


@router.get("/orders/quote")
def order_quote(kilograms: float) -> dict:
    return {"total": quote(kilograms)}

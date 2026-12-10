from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import repository
from app.db.session import get_db
from app.services.registration import register
from app.utils.formatting import title_case

router = APIRouter(prefix="/api/farmers")


class FarmerIn(BaseModel):
    name: str
    phone: str
    cooperative_id: int


@router.post("")
def register_farmer(payload: FarmerIn, db: Session = Depends(get_db)) -> dict:
    farmer = register(db, payload.name, payload.phone, payload.cooperative_id)
    return {"id": farmer.id, "name": title_case(farmer.name)}


@router.get("/{farmer_id}")
def get_farmer(farmer_id: int, db: Session = Depends(get_db)) -> dict:
    farmer = repository.get_farmer(db, farmer_id)
    if farmer is None:
        raise HTTPException(404, "Farmer not found")
    return {"id": farmer.id, "name": title_case(farmer.name)}

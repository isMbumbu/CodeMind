from sqlalchemy.orm import Session

from app.db.models import Farmer


def create_farmer(db: Session, name: str, phone: str, cooperative_id: int) -> Farmer:
    farmer = Farmer(name=name, phone=phone, cooperative_id=cooperative_id)
    db.add(farmer)
    db.commit()
    return farmer


def get_farmer(db: Session, farmer_id: int) -> Farmer | None:
    return db.get(Farmer, farmer_id)

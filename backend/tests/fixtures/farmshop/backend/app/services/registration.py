from sqlalchemy.orm import Session

from app.db import repository
from app.db.models import Farmer
from app.integrations.sms import send_welcome_sms
from app.utils.formatting import title_case
from app.utils.phone import normalize_phone


def register(db: Session, name: str, phone: str, cooperative_id: int) -> Farmer:
    """Create a farmer and welcome them by SMS."""
    clean = normalize_phone(phone)
    farmer = repository.create_farmer(db, title_case(name), clean, cooperative_id)
    send_welcome_sms(clean)
    return farmer

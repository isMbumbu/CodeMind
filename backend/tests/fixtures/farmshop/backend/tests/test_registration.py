from unittest.mock import MagicMock, patch

from app.services.registration import register


def test_register_normalizes_phone() -> None:
    db = MagicMock()
    with patch("app.services.registration.send_welcome_sms") as sms:
        register(db, "jane wanjiru", "0712 345 678", 1)
    sms.assert_called_once_with("+254712345678")

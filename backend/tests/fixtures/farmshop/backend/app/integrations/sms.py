import os

import httpx

SMS_API_URL = "https://api.sms.example/v1/messages"


def send_welcome_sms(phone: str) -> None:
    httpx.post(
        SMS_API_URL,
        headers={"Authorization": f"Bearer {os.environ['SMS_API_KEY']}"},
        json={"to": phone, "text": "Welcome to the cooperative!"},
        timeout=10,
    )

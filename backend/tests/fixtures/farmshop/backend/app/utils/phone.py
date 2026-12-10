import re


def normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    return "+254" + digits[-9:]


def unused_helper(value: str) -> str:
    # Nothing calls this: the analysis should report it as unused.
    return value.strip()

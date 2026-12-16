from typing import Any

HIDDEN = {"password_hash", "token_hash", "csrf_hash", "source_bytes"}


def row(obj: Any, exclude: set[str] | None = None) -> dict:
    skip = HIDDEN | (exclude or set())
    return {c.name: getattr(obj, c.name) for c in obj.__table__.columns if c.name not in skip}

"""Pagination and free-text search helpers. Totals travel in headers so list bodies stay plain arrays."""
from fastapi import Query, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session


class Page:
    def __init__(self, page: int = Query(1, ge=1), page_size: int = Query(100, ge=1, le=500)):
        self.page = page
        self.page_size = page_size

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size

    def slice(self, rows: list) -> list:
        return rows[self.offset:self.offset + self.page_size]

    def headers(self, response: Response, total: int) -> None:
        response.headers["X-Total-Count"] = str(total)
        response.headers["X-Page"] = str(self.page)
        response.headers["X-Page-Size"] = str(self.page_size)


def like(term: str) -> str:
    escaped = term.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def text_filter(columns, term: str | None):
    if not term or not term.strip():
        return None
    pattern = like(term[:100])
    return or_(*(c.ilike(pattern, escape="\\") for c in columns))


def count(db: Session, stmt) -> int:
    return db.execute(select(func.count()).select_from(stmt.order_by(None).subquery())).scalar_one()

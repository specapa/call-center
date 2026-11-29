"""Общие схемы ответов и пагинации."""

from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class ErrorBody(BaseModel):
    error: str
    message: str
    detail: object | None = None
    constraint: str | None = None


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


ERROR_RESPONSES = {
    400: {"model": ErrorBody, "description": "Бизнес-ошибка или некорректный запрос"},
    404: {"model": ErrorBody, "description": "Объект не найден либо ссылка битая"},
    409: {"model": ErrorBody, "description": "Конфликт уникальности, блокировки или сериализации"},
    422: {"model": ErrorBody, "description": "Нарушение CHECK или ошибка валидации"},
}


class PageQuery(BaseModel):
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)
    sort_by: str | None = None
    sort_dir: str = "asc"

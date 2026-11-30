"""Преобразование кодов PostgreSQL в HTTP-ответы."""

from __future__ import annotations

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.errors import ImportFileError, NotFoundError, QueueEmptyError


def _payload(error: str, message: str, **extra: object) -> dict:
    body = {"error": error, "message": message}
    for key, value in extra.items():
        if value is not None:
            body[key] = value
    return body


def status_for_pg(exc: psycopg.Error) -> int:
    sqlstate = exc.sqlstate or ""
    detail = exc.diag.message_detail or ""
    primary = (exc.diag.message_primary or "").lower()

    if isinstance(exc, psycopg.errors.UniqueViolation) or sqlstate == "23505":
        return 409
    if isinstance(exc, psycopg.errors.ExclusionViolation) or sqlstate == "23P01":
        return 409
    if isinstance(exc, psycopg.errors.SerializationFailure) or sqlstate == "40001":
        return 409
    if isinstance(exc, psycopg.errors.DeadlockDetected) or sqlstate == "40P01":
        return 409
    if isinstance(exc, psycopg.errors.ForeignKeyViolation) or sqlstate == "23503":
        if "is not present" in detail:
            return 404
        return 409
    if isinstance(exc, psycopg.errors.CheckViolation) or sqlstate == "23514":
        return 422
    if isinstance(exc, psycopg.errors.InvalidTextRepresentation) or sqlstate == "22P02":
        return 422
    if isinstance(exc, psycopg.errors.RaiseException) or sqlstate == "P0001":
        if any(word in primary for word in ("блокир", "не актив", "лимит одновремен")):
            return 409
        return 400
    return 400


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(psycopg.Error)
    async def handle_pg(_request: Request, exc: psycopg.Error) -> JSONResponse:
        return JSONResponse(
            status_code=status_for_pg(exc),
            content=_payload(
                exc.sqlstate or "database_error",
                exc.diag.message_primary or "Ошибка базы данных",
                detail=exc.diag.message_detail,
                constraint=exc.diag.constraint_name,
            ),
        )

    @app.exception_handler(NotFoundError)
    async def handle_not_found(_request: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content=_payload("not_found", exc.message))

    @app.exception_handler(QueueEmptyError)
    async def handle_empty(_request: Request, exc: QueueEmptyError) -> JSONResponse:
        return JSONResponse(status_code=404, content=_payload("queue_empty", exc.message))

    @app.exception_handler(ImportFileError)
    async def handle_import(_request: Request, exc: ImportFileError) -> JSONResponse:
        return JSONResponse(status_code=400, content=_payload("import_file", exc.message))

    @app.exception_handler(RequestValidationError)
    async def handle_validation(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=_payload("validation_error", "Ошибка валидации запроса", detail=exc.errors()),
        )

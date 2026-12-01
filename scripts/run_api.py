"""Локальный запуск API. На Windows psycopg требует SelectorEventLoop, а uvicorn берёт цикл до импорта приложения."""

from __future__ import annotations

import asyncio
import selectors
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

if sys.platform == "win32":
    # uvicorn 0.36+ сам выбирает ProactorEventLoop и игнорирует политику цикла.
    import uvicorn.loops.asyncio as uvicorn_loops

    def _selector_factory(use_subprocess: bool = False):
        def _new() -> asyncio.AbstractEventLoop:
            return asyncio.SelectorEventLoop(selectors.SelectSelector())

        return _new

    uvicorn_loops.asyncio_loop_factory = _selector_factory

import uvicorn

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=False)

"""Подключения скриптов. Пароли читаются из окружения."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


def app_dsn() -> str:
    dsn = os.environ.get("DATABASE_URL", "")
    if not dsn:
        raise RuntimeError("Задайте DATABASE_URL")
    if "coldcall_app" not in dsn.split("@", 1)[0]:
        raise RuntimeError("Скрипты загрузки данных приложения используют роль coldcall_app")
    return dsn


def migrator_dsn() -> str:
    dsn = os.environ.get("MIGRATION_DATABASE_URL", "")
    if not dsn:
        raise RuntimeError("Задайте MIGRATION_DATABASE_URL")
    if "coldcall_migrator" not in dsn.split("@", 1)[0]:
        raise RuntimeError("DDL и отключение триггеров выполняются ролью coldcall_migrator")
    return dsn

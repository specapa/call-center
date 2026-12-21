"""ColdCall CRM application package."""

from __future__ import annotations

import asyncio
import sys

# psycopg async не работает с ProactorEventLoop, который Windows ставит по умолчанию.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

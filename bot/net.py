"""Reintentos ante cortes de red (el bot corre en un portátil con Wi‑Fi inestable)."""
import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

import aiohttp

log = logging.getLogger("bot.net")
T = TypeVar("T")

# ServerDisconnectedError y compañía heredan de ClientConnectionError.
NET_ERRORS = (aiohttp.ClientConnectionError, asyncio.TimeoutError)


async def retry(factory: Callable[[], Awaitable[T]], what: str, attempts: int = 3, delay: float = 1.5) -> T:
    """Ejecuta factory() y lo reintenta si falla por un corte de red."""
    for i in range(attempts):
        try:
            return await factory()
        except NET_ERRORS as e:
            if i == attempts - 1:
                raise
            log.warning("Corte de red al %s (%s); reintento %d/%d", what, type(e).__name__, i + 1, attempts - 1)
            await asyncio.sleep(delay * (i + 1))

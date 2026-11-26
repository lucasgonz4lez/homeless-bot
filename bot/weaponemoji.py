"""Emojis de armas para el anuncio de los eventos: cada persona apuntada sale con el icono del arma principal
de su build. Son emojis de la aplicación (del bot, no ocupan huecos del servidor; hasta 2000). Se crean la
primera vez que hacen falta, con el icono de render.albiononline.com, y se reutilizan siempre.
"""
import asyncio
import hashlib
import io
import logging
import re

import aiohttp
import discord
from PIL import Image

log = logging.getLogger("bot.weaponemoji")
PREFIX = "w_"
SIZE = 128

_by_name: dict[str, str] = {}  # nombre del emoji → "<:w_x:id>"
_loaded = False
_failed: set[str] = set()  # familias sin icono: no se reintenta en cada mensaje
_lock = asyncio.Lock()


def emoji_name(family: str) -> str:
    name = PREFIX + re.sub(r"[^A-Za-z0-9_]", "", family)
    if len(name) > 32:  # límite de Discord
        name = name[:21] + "_" + hashlib.md5(family.encode()).hexdigest()[:10]
    return name


def get(family: str | None) -> str | None:
    """El emoji ya creado de esa arma (o None). Síncrono: lo usa build_embed."""
    return _by_name.get(emoji_name(family)) if family else None


async def _image(session: aiohttp.ClientSession, code: str) -> bytes | None:
    url = f"https://render.albiononline.com/v1/item/{code}.png?size={SIZE}"
    async with session.get(url) as r:
        if r.status != 200:
            return None
        data = await r.read()
    img = Image.open(io.BytesIO(data)).convert("RGBA")
    box = img.getbbox()  # el icono trae mucho margen transparente: recortado se ve más grande
    if box:
        img = img.crop(box)
    side = max(img.size)
    square = Image.new("RGBA", (side, side))
    square.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
    out = io.BytesIO()
    square.resize((SIZE, SIZE), Image.LANCZOS).save(out, "PNG", optimize=True)
    return out.getvalue()


async def ensure(bot: discord.Client, families: set[str], items: dict) -> None:
    """Crea los emojis que falten. items = albion.json por id de familia (para saber el tier del icono)."""
    global _loaded
    async with _lock:
        if not _loaded:
            for e in await bot.fetch_application_emojis():
                if e.name.startswith(PREFIX):
                    _by_name[e.name] = str(e)
            _loaded = True
            log.info("%d emojis de armas cargados", len(_by_name))
        todo = [f for f in families if f and emoji_name(f) not in _by_name and f not in _failed]
        if not todo:
            return
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
            for fam in todo:
                it = items.get(fam) or {}
                code = f"T{it['t']}_{fam}" if it.get("t") else fam
                try:
                    img = await _image(session, code)
                    if not img:
                        _failed.add(fam)
                        log.warning("No hay icono para %s", code)
                        continue
                    e = await bot.create_application_emoji(name=emoji_name(fam), image=img)
                    _by_name[e.name] = str(e)
                    log.info("Emoji de arma creado: %s", e.name)
                except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
                    log.warning("No pude bajar el icono de %s: %s", code, e)
                except discord.HTTPException as e:
                    _failed.add(fam)
                    log.warning("Discord no aceptó el emoji de %s: %s", fam, e)

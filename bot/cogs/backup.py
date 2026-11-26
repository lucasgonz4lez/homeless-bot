"""Copia diaria de la base de datos: se guarda en data/backups (14 días) y se sube a un canal privado de Discord,
para que sobreviva aunque falle el disco del servidor. Usa una conexión aparte: solo copia datos ya confirmados
y no molesta al bot. Cada copia se verifica antes de darla por buena.

Restaurar: bajar el .db.gz del canal, gunzip, parar el bot, sustituir data/bot.db y arrancar.
"""
import asyncio
import datetime as dt
import gzip
import logging
import shutil
import sqlite3
from pathlib import Path
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands, tasks

from bot import config

log = logging.getLogger("bot.backup")
KEEP = 14
MAX_UPLOAD = 9 * 1024 * 1024  # 10 MB es el límite de Discord sin boosts


def make_copy(src: str, gz_path: Path) -> dict:
    """Copia src a gz_path (gzip), comprueba la integridad y devuelve el resumen. Lanza excepción si algo falla."""
    tmp = gz_path.with_suffix("")  # bot-FECHA.db
    tmp.unlink(missing_ok=True)
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    dest = sqlite3.connect(tmp)
    try:
        source.backup(dest)
        check = dest.execute("PRAGMA integrity_check").fetchone()[0]
        if check != "ok":
            raise RuntimeError(f"integrity_check: {check}")
        stats = {"saldos": dest.execute("SELECT COUNT(*) FROM balances WHERE amount != 0").fetchone()[0],
                 "eventos": dest.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                 "repartos": dest.execute("SELECT COUNT(*) FROM event_splits").fetchone()[0]}
    finally:
        dest.close()
        source.close()
    with open(tmp, "rb") as fin, gzip.open(gz_path, "wb") as fout:
        shutil.copyfileobj(fin, fout)
    tmp.unlink()
    return stats


def rotate(folder: Path, keep: int = KEEP) -> None:
    for old in sorted(folder.glob("bot-*.db.gz"))[:-keep]:
        old.unlink()


class Backup(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.folder = Path(config.DB_PATH).parent / "backups"

    async def cog_load(self):
        self.daily.start()
        self.bot.loop.create_task(self.catch_up())

    async def cog_unload(self):
        self.daily.cancel()

    async def catch_up(self):
        """Si el bot estaba apagado a la hora de la copia, la hace al arrancar."""
        await self.bot.wait_until_ready()
        if not self.path_today().exists():
            await self.run()

    def path_today(self) -> Path:
        return self.folder / f"bot-{dt.datetime.now(ZoneInfo(config.TIMEZONE)):%Y-%m-%d}.db.gz"

    async def run(self) -> None:
        channel = self.bot.get_channel(config.BACKUP_CHANNEL_ID)
        path = self.path_today()
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            stats = await asyncio.to_thread(make_copy, config.DB_PATH, path)
            rotate(self.folder)
            size = path.stat().st_size
            log.info("Copia hecha: %s (%d bytes) %s", path.name, size, stats)
            if not channel:
                log.error("No encuentro el canal de copias: esta copia solo está en el servidor")
                return
            text = (f"🗄️ Copia verificada · {stats['saldos']} saldos, {stats['eventos']} eventos, "
                    f"{stats['repartos']} repartos")
            if size > MAX_UPLOAD:
                await channel.send(f"⚠️ {text}, pero pesa demasiado para subirla: solo está en el servidor.")
            else:
                await channel.send(text, file=discord.File(path))
        except Exception as e:
            log.exception("Falló la copia de seguridad")
            if channel:
                try:
                    await channel.send(f"🚨 **Ha fallado la copia de hoy**: `{e!r}`"[:1900])
                except discord.HTTPException:
                    pass

    @tasks.loop(time=dt.time(4, 0, tzinfo=ZoneInfo(config.TIMEZONE)))
    async def daily(self):
        await self.run()

    @daily.before_loop
    async def before(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(Backup(bot))

"""Aviso al staff cuando alguien se va del gremio en Albion.

- Cada 15 min pide la lista de miembros del gremio a la API (con t=… para no recibir copias viejas) y la compara
  con la última que guardó (tabla albion_guild_members). La primera vez solo la guarda.
- Si falta alguien, antes de avisar lo confirma preguntando por el jugador: la API a veces da listas incompletas o
  viejas. Si sigue en el gremio, no pasa nada; si la API falla, se vuelve a mirar en la siguiente vuelta.
- Si tiene la cuenta de Discord vinculada, se le quitan los roles del gremio (config.GUILD_ROLE_IDS).
- El aviso va al canal de logs del staff (el de los tickets): nick, gremio nuevo, desde cuándo estaba, y su
  cuenta de Discord si está vinculada (con sus roles). También se actualiza el gremio guardado en su vínculo.
"""
import asyncio
import logging
import time

import aiohttp
import discord
from discord.ext import commands, tasks

from bot import config

log = logging.getLogger("bot.guildwatch")
SCHEMA = """
CREATE TABLE IF NOT EXISTS albion_guild_members (
    player_id TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    joined_at INTEGER,          -- cuándo lo vio el bot por primera vez (NULL = ya estaba al empezar a vigilar)
    seen_at   INTEGER NOT NULL,
    left_at   INTEGER           -- se fue (ya avisado); si la API lo vuelve a dar, se confirma antes de creérselo
);
"""
LEFT = 0xE67E22


class GuildWatch(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self.session: aiohttp.ClientSession | None = None

    async def cog_load(self):
        await self.db.conn.executescript(SCHEMA)
        await self.db.conn.commit()
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25),
                                             headers={"User-Agent": "los-vagabundos-discord-bot"})
        if config.ALBION_GUILD_ID:
            self.watch.start()

    async def cog_unload(self):
        self.watch.cancel()
        await self.session.close()

    async def get(self, path: str, tries: int = 3):
        """GET a la API de Albion con reintentos (falla a ratos y a veces devuelve el cuerpo vacío)."""
        for i in range(tries):
            try:
                async with self.session.get(f"{config.ALBION_API}{path}", params={"t": int(time.time())}) as r:
                    r.raise_for_status()
                    data = await r.json(content_type=None)
                    if data is not None:
                        return data
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
                log.debug("API %s: %r", path, e)
            await asyncio.sleep(3 * (i + 1))
        return None

    @tasks.loop(minutes=15)
    async def watch(self):
        try:
            await self.check()
        except Exception:
            log.exception("Fallo revisando los miembros del gremio de Albion")

    @watch.before_loop
    async def before(self):
        await self.bot.wait_until_ready()

    async def check(self) -> None:
        gid = config.ALBION_GUILD_ID
        members = await self.get(f"/guilds/{gid}/members")
        if not members:
            return  # API caída: otra vez será
        now = int(time.time())
        current = {m["Id"]: m["Name"] for m in members}
        rows = {r["player_id"]: r for r in await self.db._all("SELECT * FROM albion_guild_members")}
        known = {pid: r for pid, r in rows.items() if not r["left_at"]}
        first = not rows
        for pid in [p for p in current if p in rows and rows[p]["left_at"]]:
            player = await self.get(f"/players/{pid}")  # ¿ha vuelto de verdad o es una lista vieja?
            if player and player.get("GuildId") == gid:
                await self.db.conn.execute("UPDATE albion_guild_members SET left_at = NULL, joined_at = ? "
                                           "WHERE player_id = ?", (now, pid))
                log.info("%s ha vuelto al gremio de Albion", current[pid])
            else:
                del current[pid]
        if not first and len(current) < len(known) / 2:
            log.warning("La API da %d miembros del gremio (antes %d): no me fío, lo miro luego", len(current), len(known))
            return
        await self.db.conn.executemany(
            "INSERT INTO albion_guild_members (player_id, name, joined_at, seen_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(player_id) DO UPDATE SET name = excluded.name, seen_at = excluded.seen_at",
            [(pid, name, None if first else now, now) for pid, name in current.items()])
        await self.db.conn.commit()
        if first:
            log.info("Miembros del gremio de Albion guardados: %d (a partir de ahora aviso de las salidas)", len(current))
            return
        for pid in known.keys() - current.keys():
            player = await self.get(f"/players/{pid}")
            if not player:
                continue  # sin confirmar: se vuelve a mirar en la siguiente vuelta
            if player.get("GuildId") == gid:
                continue  # la lista venía incompleta: sigue en el gremio
            await self.db.conn.execute("UPDATE albion_guild_members SET left_at = ? WHERE player_id = ?", (now, pid))
            await self.db.conn.execute("UPDATE albion_links SET albion_guild = ? WHERE player_id = ?",
                                       (player.get("GuildName") or "", pid))
            await self.db.conn.commit()
            log.info("%s se ha ido del gremio de Albion (ahora: %s)", player.get("Name"), player.get("GuildName") or "sin gremio")
            await self.announce(known[pid], player)

    async def strip_roles(self, member: discord.Member, name: str) -> tuple[list, list]:
        """Le quita los roles del gremio (config.GUILD_ROLE_IDS). Devuelve (quitados, los que no pude)."""
        roles = [r for r in member.roles if r.id in config.GUILD_ROLE_IDS]
        if not roles:
            return [], []
        try:
            await member.remove_roles(*roles, reason=f"{name} se ha ido del gremio en Albion")
            log.info("Roles del gremio quitados a %s: %s", member, ", ".join(r.name for r in roles))
            return roles, []
        except discord.HTTPException as e:
            log.warning("No pude quitar los roles del gremio a %s: %s", member, e)
            return [], roles

    async def announce(self, row: dict, player: dict) -> None:
        guild = self.bot.get_guild(config.GUILD_ID) if config.GUILD_ID else (self.bot.guilds or [None])[0]
        tickets = self.bot.get_cog("Tickets")
        if not guild or not tickets:
            return
        name = player.get("Name") or row["name"]
        e = discord.Embed(title=f"🚪 {name} se ha ido del gremio en Albion", color=LEFT,
                          url=f"https://albiononline.com/killboard/player/{row['player_id']}")
        new = player.get("GuildName")
        e.add_field(name="Ahora está en", value=discord.utils.escape_markdown(
            new + (f" [{player['AllianceName']}]" if player.get("AllianceName") else "") if new else "Sin gremio"))
        e.add_field(name="Estaba desde", value=f"<t:{row['joined_at']}:D>" if row["joined_at"] else "antes del 18/11/2026")
        e.add_field(name="Visto en el gremio por última vez", value=f"<t:{row['seen_at']}:R>")
        link = await self.db._one("SELECT user_id FROM albion_links WHERE player_id = ?", (row["player_id"],))
        member = link and guild.get_member(link["user_id"])
        if member:
            removed, failed = await self.strip_roles(member, name)
            roles = [r.mention for r in reversed(member.roles) if not r.is_default() and r not in removed]
            e.add_field(name="Discord", value=f"{member.mention} · sigue en el servidor", inline=False)
            if removed:
                e.add_field(name="Roles del gremio quitados", value=" ".join(r.mention for r in removed), inline=False)
            if failed:
                e.add_field(name="⚠️ No pude quitar", value=" ".join(r.mention for r in failed), inline=False)
            e.add_field(name="Roles que le quedan", value=" ".join(roles)[:1024] or "ninguno", inline=False)
        elif link:
            e.add_field(name="Discord", value=f"<@{link['user_id']}> · ya no está en el servidor", inline=False)
        else:
            e.add_field(name="Discord", value="Sin cuenta vinculada", inline=False)
        e.timestamp = discord.utils.utcnow()
        await tickets.log_event(guild, e)


async def setup(bot):
    await bot.add_cog(GuildWatch(bot))

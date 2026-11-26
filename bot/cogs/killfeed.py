"""Kills y muertes del gremio en un canal, sacadas de la API pública de Albion (gameinfo).

- /events?guildId solo devuelve kills del gremio; las muertes se piden jugador por jugador (/players/<id>/deaths).
- La primera vez marca todo como visto para no inundar el canal.
- Las peticiones llevan un parámetro que cambia (t=…): sin él, algún nodo de la API devolvía datos de hace días.
- Tras un corte solo publica lo de las últimas horas, y como mucho unos pocos eventos por vuelta.
"""
import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone

import aiohttp
import discord
from discord.ext import commands, tasks

from bot import config

log = logging.getLogger("bot.killfeed")
KILL, DEATH = 0x2ECC71, 0xE74C3C
MAX_AGE = 3 * 3600        # no publicar nada más antiguo
MAX_POSTS = 15            # por vuelta; el resto sale en la siguiente
MEMBERS_TTL = 3600
RENDER = "https://render.albiononline.com/v1/item/{}.png?size=96"
SCHEMA = """
CREATE TABLE IF NOT EXISTS killfeed_seen (
    event_id INTEGER PRIMARY KEY,
    at       REAL NOT NULL
);
-- todo lo que ve el bot, para las estadísticas de la web (no se borra)
CREATE TABLE IF NOT EXISTS kill_events (
    event_id     INTEGER PRIMARY KEY,
    ts           INTEGER NOT NULL,
    is_kill      INTEGER NOT NULL,   -- 1 = mató uno del gremio, 0 = murió uno del gremio
    killer       TEXT, killer_guild TEXT, killer_ip REAL,
    victim       TEXT, victim_guild TEXT, victim_ip REAL,
    fame         INTEGER NOT NULL DEFAULT 0,
    our_weapon   TEXT,               -- arma del nuestro (asesino en kills, víctima en muertes)
    attackers    INTEGER,            -- cuántos participaron en matar
    helpers      TEXT                -- JSON: otros del gremio que participaron (asistencias)
    -- battle_id INTEGER: la pelea de Albion (BattleId); se añade con ALTER en cog_load
);
CREATE INDEX IF NOT EXISTS kill_events_ts ON kill_events(ts);
CREATE TABLE IF NOT EXISTS item_names (
    family TEXT PRIMARY KEY,
    name   TEXT NOT NULL
);
"""
TIER_WORDS = re.compile(r"\s+del?\s+(novato|aprendiz|iniciado|adepto|experto|maestro|gran maestro|anciano)$", re.I)


def weapon_of(p: dict) -> str | None:
    return ((p.get("Equipment") or {}).get("MainHand") or {}).get("Type")


def family(item: str) -> str:
    """T5_2H_SHAPESHIFTER_SET1@2 → 2H_SHAPESHIFTER_SET1 (el arma sin tier ni encantamiento)."""
    return re.sub(r"^T\d_", "", item.split("@")[0])


def kill_row(ev: dict, guild_id: str) -> tuple | None:
    killer, victim = ev["Killer"], ev["Victim"]
    if killer.get("GuildId") == guild_id:
        is_kill, ours = 1, killer
    elif victim.get("GuildId") == guild_id:
        is_kill, ours = 0, victim
    else:
        return None
    helpers = sorted({p["Name"] for p in ev.get("Participants") or []
                      if p.get("GuildId") == guild_id and p.get("Name") != killer.get("Name")}) if is_kill else []
    return (ev["EventId"], event_ts(ev), is_kill,
            killer.get("Name"), killer.get("GuildName") or "", killer.get("AverageItemPower") or 0,
            victim.get("Name"), victim.get("GuildName") or "", victim.get("AverageItemPower") or 0,
            int(ev.get("TotalVictimKillFame") or 0), weapon_of(ours),
            ev.get("numberOfParticipants") or len(ev.get("Participants") or []) or 1,
            json.dumps(helpers, ensure_ascii=False), ev.get("BattleId") or ev["EventId"])


async def store(conn, events: list[dict], guild_id: str) -> None:
    rows = [r for r in (kill_row(e, guild_id) for e in events) if r]
    await conn.executemany(
        "INSERT OR IGNORE INTO kill_events (event_id, ts, is_kill, killer, killer_guild, killer_ip, victim, "
        "victim_guild, victim_ip, fame, our_weapon, attackers, helpers, battle_id) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    await conn.commit()


def fmt(n: int) -> str:
    return f"{int(n):,}".replace(",", ".")


def event_ts(ev: dict) -> int:
    return int(datetime.strptime(ev["TimeStamp"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp())


def side(p: dict) -> str:
    name = discord.utils.escape_markdown(p.get("Name") or "?")
    guild = discord.utils.escape_markdown(p.get("GuildName") or "sin gremio")
    return f"**{name}**\n{guild}\nIP {int(p.get('AverageItemPower') or 0)}"


def build_embed(ev: dict, guild_id: str) -> discord.Embed:
    killer, victim = ev["Killer"], ev["Victim"]
    ours = killer.get("GuildId") == guild_id
    title = f"⚔️ {killer['Name']} mató a {victim['Name']}" if ours else f"☠️ {victim['Name']} murió contra {killer['Name']}"
    e = discord.Embed(title=title[:256], color=KILL if ours else DEATH,
                      url=f"https://albiononline.com/killboard/kill/{ev['EventId']}")
    e.add_field(name="Asesino", value=side(killer), inline=True)
    e.add_field(name="Víctima", value=side(victim), inline=True)
    e.add_field(name="Fama", value=fmt(ev.get("TotalVictimKillFame") or 0), inline=True)
    helpers = [p["Name"] for p in ev.get("Participants") or [] if p.get("Name") != killer["Name"]]
    if helpers:
        e.add_field(name=f"Ayudaron ({len(helpers)})", value=discord.utils.escape_markdown(", ".join(helpers))[:1024],
                    inline=False)
    e.description = f"<t:{event_ts(ev)}:R>"
    weapon = (victim.get("Equipment") or {}).get("MainHand") or (killer.get("Equipment") or {}).get("MainHand")
    if weapon and weapon.get("Type"):
        e.set_thumbnail(url=RENDER.format(weapon["Type"]))
    return e


class KillFeed(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self.session: aiohttp.ClientSession | None = None
        self.members: list[str] = []
        self.members_at = 0.0

    async def cog_load(self):
        await self.db.conn.executescript(SCHEMA)
        cols = {r[1] for r in await (await self.db.conn.execute("PRAGMA table_info(kill_events)")).fetchall()}
        if "battle_id" not in cols:
            await self.db.conn.execute("ALTER TABLE kill_events ADD COLUMN battle_id INTEGER")
        await self.db.conn.commit()
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25),
                                             headers={"User-Agent": "los-vagabundos-discord-bot"})
        if config.ALBION_GUILD_ID and config.KILLS_CHANNEL_ID:
            self.poll.start()

    async def cog_unload(self):
        self.poll.cancel()
        await self.session.close()

    async def get(self, path: str, fresh: bool = False):
        if fresh:  # algún nodo de la API sirve copias de días atrás (visto el 2026-11-18: kills paradas 3 días)
            path += ("&" if "?" in path else "?") + f"t={int(time.time())}"
        async with self.session.get(config.ALBION_API + path) as r:
            r.raise_for_status()
            return await r.json(content_type=None)

    async def collect(self) -> list[dict]:
        """Devuelve los eventos del gremio. Lanza si falla la lista principal; un jugador que falle se reintenta luego."""
        gid = config.ALBION_GUILD_ID
        events = await self.get(f"/events?guildId={gid}&limit=51&offset=0", fresh=True)
        if time.time() - self.members_at > MEMBERS_TTL:
            self.members = [m["Id"] for m in await self.get(f"/guilds/{gid}/members", fresh=True)]
            self.members_at = time.time()
        for pid in self.members:
            try:
                events += await self.get(f"/players/{pid}/deaths", fresh=True)
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                log.debug("Muertes de %s: %r", pid, e)
            await asyncio.sleep(0.3)  # la API es de todos: sin ráfagas
        return list({e["EventId"]: e for e in events}.values())

    async def tick(self) -> int:
        channel = self.bot.get_channel(config.KILLS_CHANNEL_ID)
        if not channel:
            log.warning("No encuentro el canal de kills")
            return 0
        events = await self.collect()
        await store(self.db.conn, events, config.ALBION_GUILD_ID)
        first = not await self.db._one("SELECT 1 AS x FROM killfeed_seen LIMIT 1")
        seen = {r["event_id"] for r in await self.db._all("SELECT event_id FROM killfeed_seen")}
        fresh = sorted((e for e in events if e["EventId"] not in seen), key=lambda e: e["TimeStamp"])
        now, posted = time.time(), 0
        for ev in fresh:
            recent = now - event_ts(ev) <= MAX_AGE
            if recent and not first:
                if posted >= MAX_POSTS:
                    break  # sin marcar: sale en la siguiente vuelta
                await channel.send(embed=build_embed(ev, config.ALBION_GUILD_ID),
                                   allowed_mentions=discord.AllowedMentions.none(),
                                   silent=True)  # sin sonido ni aviso al móvil: en #kills solo suenan las menciones
                posted += 1
            await self.db.conn.execute("INSERT OR IGNORE INTO killfeed_seen (event_id, at) VALUES (?, ?)",
                                       (ev["EventId"], now))
            await self.db.conn.commit()  # uno a uno: si Discord falla a mitad, no se repite lo ya publicado
        await self.db.conn.execute("DELETE FROM killfeed_seen WHERE at < ?", (now - 30 * 24 * 3600,))
        await self.db.conn.commit()
        return posted

    async def item_names(self, families: set[str]) -> dict[str, str]:
        """Nombre en español de cada arma (se pregunta una vez a la API y se guarda)."""
        rows = await self.db._all("SELECT family, name FROM item_names")
        names = {r["family"]: r["name"] for r in rows}
        for fam in sorted(families - names.keys())[:10]:  # pocas por vez: la página no debe esperar mucho
            try:
                data = await self.get(f"/items/T4_{fam}/data")
                name = TIER_WORDS.sub("", (data.get("localizedNames") or {}).get("ES-ES") or "").strip()
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
                log.debug("Nombre de %s: %r", fam, e)
                continue
            if name:
                names[fam] = name
                await self.db.conn.execute("INSERT OR REPLACE INTO item_names VALUES (?, ?)", (fam, name))
        await self.db.conn.commit()
        return names

    @tasks.loop(minutes=2)
    async def poll(self):
        try:
            n = await self.tick()
            if n:
                log.info("Kill feed: %d publicados", n)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError) as e:
            log.warning("API de Albion: %r (se reintenta)", e)  # es habitual que falle a ratos
        except discord.HTTPException as e:
            log.warning("No pude publicar en el canal de kills: %s", e)

    @poll.before_loop
    async def before(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(KillFeed(bot))

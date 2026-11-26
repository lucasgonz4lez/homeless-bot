"""Panel de actividad del servidor (canal 📊・actividad): voz, entradas a voz y mensajes de cada miembro.

- Se apunta todo al momento: cada sesión de voz (entrada → salida) y cuántos mensajes escribe cada uno al día.
  Cambiar de canal de voz no cuenta como entrada nueva. Los bots no cuentan.
- Si el bot se apaga, las sesiones abiertas se cierran a la hora del último latido (cada minuto) y al volver
  se abren otra vez las de quien siga en voz (sin contar entrada).
- La primera vez cuenta los mensajes de los últimos ACTIVITY_BACKFILL_DAYS días leyendo el historial de los
  canales. La voz no se puede recuperar: empieza a contar desde que se instaló.
- Cada 2 min se actualizan los mensajes del panel (resumen, más activos y menos activos de la semana y del mes);
  solo se edita lo que cambia. Si alguien borra uno, se vuelve a publicar el panel entero.
- Analiza a los miembros con alguno de los roles ACTIVITY_ROLE_IDS (por defecto MIEMBRO, contenido y cooldown).
"""
import asyncio
import json
import logging
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands, tasks

from bot import config
from bot.net import NET_ERRORS

log = logging.getLogger("bot.activity")
SCHEMA = """
CREATE TABLE IF NOT EXISTS activity_voice (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    start      REAL NOT NULL,
    end        REAL,                 -- NULL = sigue en voz
    joined     INTEGER NOT NULL      -- 1 = entrada de verdad (no cambio de canal ni reapertura al arrancar)
);
CREATE INDEX IF NOT EXISTS activity_voice_user ON activity_voice(user_id);
CREATE INDEX IF NOT EXISTS activity_voice_open ON activity_voice(end);
CREATE TABLE IF NOT EXISTS activity_msgs (
    user_id INTEGER NOT NULL,
    day     TEXT NOT NULL,           -- AAAA-MM-DD en hora de España
    count   INTEGER NOT NULL,
    PRIMARY KEY (user_id, day)
);
CREATE TABLE IF NOT EXISTS activity_seen (
    user_id  INTEGER PRIMARY KEY,
    last_msg REAL,
    last_voice REAL
);
CREATE TABLE IF NOT EXISTS activity_state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""
TZ = ZoneInfo(config.TIMEZONE)
GREEN, YELLOW, ORANGE, RED, GREY = "🟢", "🟡", "🟠", "🔴", "⚫"


def day_of(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d")


def dur(sec: float) -> str:
    m = int(sec // 60)
    d, h, m = m // 1440, m // 60 % 24, m % 60
    if d:
        return f"{d}d {h}h"
    if h:
        return f"{h}h {m}m"
    return f"{m}m"


def ago(sec: float) -> str:
    m = int(sec // 60)
    if m < 60:
        return f"hace {max(m, 1)}m"
    if m < 1440:
        return f"hace {m // 60}h"
    return f"hace {m // 1440}d"


def num(n: int) -> str:
    return f"{n:,}".replace(",", ".")


class Activity(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self._last: dict[str, str] = {}  # lo último que se pintó en cada mensaje del panel
        self._lock = asyncio.Lock()
        self._started = False

    async def cog_load(self):
        await self.db.conn.executescript(SCHEMA)
        await self.db.conn.commit()
        if not await self.state("backfill_until"):  # desde aquí cuenta on_message; antes, el historial
            await self.set_state("backfill_until", time.time())
        if config.ACTIVITY_CHANNEL_ID:
            self.beat.start()
            self.panel.start()

    async def cog_unload(self):
        self.beat.cancel()
        self.panel.cancel()

    @property
    def guild(self) -> discord.Guild | None:
        return self.bot.get_guild(config.GUILD_ID) if config.GUILD_ID else (self.bot.guilds or [None])[0]

    async def state(self, key: str, default=None):
        row = await self.db._one("SELECT value FROM activity_state WHERE key = ?", (key,))
        return json.loads(row["value"]) if row else default

    async def set_state(self, key: str, value) -> None:
        await self.db.conn.execute("INSERT OR REPLACE INTO activity_state (key, value) VALUES (?, ?)",
                                   (key, json.dumps(value)))
        await self.db.conn.commit()

    # ------------------------------------------------ apuntar actividad

    async def open_session(self, user_id: int, channel_id: int, joined: bool, now: float) -> None:
        await self.db.conn.execute("INSERT INTO activity_voice (user_id, channel_id, start, end, joined) "
                                   "VALUES (?, ?, ?, NULL, ?)", (user_id, channel_id, now, int(joined)))

    async def close_sessions(self, user_id: int, now: float) -> None:
        await self.db.conn.execute("UPDATE activity_voice SET end = ? WHERE user_id = ? AND end IS NULL", (now, user_id))
        await self.db.conn.execute("INSERT INTO activity_seen (user_id, last_voice) VALUES (?, ?) "
                                   "ON CONFLICT(user_id) DO UPDATE SET last_voice = excluded.last_voice", (user_id, now))

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState,
                                    after: discord.VoiceState):
        if member.bot or not self._started or (self.guild and member.guild.id != self.guild.id):
            return
        if before.channel == after.channel:
            return  # silenciar, ensordecer, directo…
        now = time.time()
        async with self._lock:
            if before.channel:
                await self.close_sessions(member.id, now)
            if after.channel:
                await self.open_session(member.id, after.channel.id, joined=before.channel is None, now=now)
            await self.db.conn.commit()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.webhook_id or not message.guild:
            return
        if self.guild and message.guild.id != self.guild.id:
            return
        await self.count_message(message.author.id, message.created_at.timestamp())
        await self.db.conn.commit()

    async def count_message(self, user_id: int, ts: float, n: int = 1) -> None:
        await self.db.conn.execute("INSERT INTO activity_msgs (user_id, day, count) VALUES (?, ?, ?) "
                                   "ON CONFLICT(user_id, day) DO UPDATE SET count = count + excluded.count",
                                   (user_id, day_of(ts), n))
        await self.db.conn.execute("INSERT INTO activity_seen (user_id, last_msg) VALUES (?, ?) "
                                   "ON CONFLICT(user_id) DO UPDATE SET last_msg = MAX(COALESCE(last_msg, 0), excluded.last_msg)",
                                   (user_id, ts))

    # ------------------------------------------------ arranque y latido

    @tasks.loop(minutes=1)
    async def beat(self):
        guild = self.guild
        if not guild:
            return
        now = time.time()
        if not self._started:
            async with self._lock:
                last = await self.state("heartbeat", now)
                # el bot estuvo apagado: lo que quedó abierto termina en el último latido
                await self.db.conn.execute("UPDATE activity_voice SET end = MAX(start, ?) WHERE end IS NULL", (last,))
                for ch in guild.voice_channels + guild.stage_channels:
                    for m in ch.members:
                        if not m.bot:
                            await self.open_session(m.id, ch.id, joined=False, now=now)
                await self.db.conn.commit()
                self._started = True
            if not await self.state("backfilled"):
                asyncio.create_task(self.backfill(guild))
        await self.set_state("heartbeat", now)

    @beat.before_loop
    async def before_beat(self):
        await self.bot.wait_until_ready()

    async def backfill(self, guild: discord.Guild) -> None:
        """Cuenta los mensajes de los últimos días leyendo el historial (una sola vez)."""
        since = discord.utils.utcnow() - timedelta(days=config.ACTIVITY_BACKFILL_DAYS)
        started = await self.state("backfill_until") or time.time()  # lo de después ya lo cuenta on_message
        until = datetime.fromtimestamp(started, tz=since.tzinfo)
        channels = [c for c in guild.text_channels + list(guild.threads) + guild.voice_channels
                    if c.permissions_for(guild.me).read_message_history]
        counts: dict[tuple[int, str], int] = {}
        last: dict[int, float] = {}
        for ch in channels:
            try:
                async for m in ch.history(limit=None, after=since, before=until):
                    if m.author.bot or m.webhook_id:
                        continue
                    ts = m.created_at.timestamp()
                    key = (m.author.id, day_of(ts))
                    counts[key] = counts.get(key, 0) + 1
                    last[m.author.id] = max(last.get(m.author.id, 0), ts)
            except (discord.HTTPException, *NET_ERRORS) as e:
                log.info("No pude leer el historial de #%s: %s", ch, e)
        async with self._lock:
            for (uid, day), n in counts.items():
                await self.db.conn.execute("INSERT INTO activity_msgs (user_id, day, count) VALUES (?, ?, ?) "
                                           "ON CONFLICT(user_id, day) DO UPDATE SET count = count + excluded.count",
                                           (uid, day, n))
            for uid, ts in last.items():
                await self.db.conn.execute("INSERT INTO activity_seen (user_id, last_msg) VALUES (?, ?) "
                                           "ON CONFLICT(user_id) DO UPDATE SET last_msg = MAX(COALESCE(last_msg, 0), excluded.last_msg)",
                                           (uid, ts))
            await self.db.conn.commit()
        await self.set_state("backfilled", True)
        log.info("Actividad: %d mensajes de %d canales contados (últimos %d días)", sum(counts.values()),
                 len(channels), config.ACTIVITY_BACKFILL_DAYS)
        self._last.clear()

    # ------------------------------------------------ cálculos

    def members(self, guild: discord.Guild) -> list[discord.Member]:
        roles = set(config.ACTIVITY_ROLE_IDS)
        return [m for m in guild.members if not m.bot and (not roles or any(r.id in roles for r in m.roles))]

    async def stats(self, since: float, now: float) -> dict[int, dict]:
        out: dict[int, dict] = {}
        for r in await self.db._all(
                "SELECT user_id, SUM(MAX(0, MIN(COALESCE(end, ?), ?) - MAX(start, ?))) AS voice, "
                "SUM(CASE WHEN joined = 1 AND start >= ? THEN 1 ELSE 0 END) AS joins "
                "FROM activity_voice WHERE COALESCE(end, ?) > ? GROUP BY user_id", (now, now, since, since, now, since)):
            out.setdefault(r["user_id"], {})["voice"] = r["voice"] or 0
            out[r["user_id"]]["joins"] = r["joins"] or 0
        for r in await self.db._all("SELECT user_id, SUM(count) AS n FROM activity_msgs WHERE day >= ? GROUP BY user_id",
                                    (day_of(since) if since else "",)):
            out.setdefault(r["user_id"], {})["msgs"] = r["n"]
        return out

    async def render(self) -> list[tuple[str, str | discord.Embed]]:
        guild = self.guild
        now = time.time()
        local = datetime.fromtimestamp(now, TZ)
        week_start = (local - timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        month_start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        members = self.members(guild)
        ids = {m.id for m in members}
        week, month, total = (await self.stats(week_start.timestamp(), now), await self.stats(month_start.timestamp(), now),
                              await self.stats(0, now))
        in_voice = {r["user_id"] for r in await self.db._all("SELECT DISTINCT user_id FROM activity_voice WHERE end IS NULL")}
        seen = {r["user_id"]: max(r["last_msg"] or 0, r["last_voice"] or 0)
                for r in await self.db._all("SELECT * FROM activity_seen")}

        def get(st, uid, k):
            return (st.get(uid) or {}).get(k, 0)

        def active(st, uid):
            return get(st, uid, "voice") >= 60 or get(st, uid, "joins") or get(st, uid, "msgs") or uid in in_voice

        def last_text(uid):
            if uid in in_voice:
                return f"{GREEN} En voz ahora"
            ts = seen.get(uid)
            if not ts:
                return f"{GREY} sin registro"
            age = now - ts
            dot = GREEN if age < 86400 else YELLOW if age < 2 * 86400 else ORANGE if age < 7 * 86400 else RED
            return f"{dot} {ago(age)}"

        def line(i, uid, st):
            return (f"**{i}.** <@{uid}> · 🎙️ **{dur(get(st, uid, 'voice'))}** · 🚪 **{get(st, uid, 'joins')}** · "
                    f"💬 **{get(st, uid, 'msgs')}** · {last_text(uid)}")

        def top(st):
            order = sorted(ids, key=lambda u: (-get(st, u, "voice"), -get(st, u, "msgs"), -get(st, u, "joins")))
            return [u for u in order if active(st, u)][:10]

        def bottom(st):
            return sorted(ids, key=lambda u: (get(st, u, "voice"), get(st, u, "joins"), get(st, u, "msgs"),
                                              u in in_voice, seen.get(u, 0)))[:20]

        def block(title, users, st, empty):
            body = "\n".join(line(i, u, st) for i, u in enumerate(users, 1)) or f"*{empty}*"
            return f"{title}\n\n{body}"[:2000]

        def sums(st):
            sel = [st[u] for u in st if u in ids]
            return sum(x.get("voice", 0) for x in sel), sum(x.get("joins", 0) for x in sel), sum(x.get("msgs", 0) for x in sel)

        wv, wj, wm = sums(week)
        mv, mj, mm = sums(month)
        tv, tj, tm = sums(total)
        w_active = sum(1 for u in ids if active(week, u))
        m_active = sum(1 for u in ids if active(month, u))
        since = await self.state("since") or now
        e = discord.Embed(title="📊 Actividad del servidor", color=0x5865F2,
                          description="Estadísticas automáticas de **mensajes**, **entradas a voz** y **tiempo conectado**.")
        if guild.icon:
            e.set_thumbnail(url=guild.icon.url)
        e.add_field(name="👥 Miembros", value=f"Analizados: **{len(ids)}**\nEn voz ahora: **{len(in_voice & ids)}**")
        e.add_field(name=f"📅 Semana · {local.strftime('%G-W%V')}",
                    value=f"Activos: **{w_active}**\nSin actividad: **{len(ids) - w_active}**")
        e.add_field(name=f"🗓️ Mes · {local.strftime('%Y-%m')}",
                    value=f"Activos: **{m_active}**\nSin actividad: **{len(ids) - m_active}**")
        e.add_field(name="📈 Actividad semanal", value=f"🎙️ Voz: **{dur(wv)}**\n🚪 Entradas: **{num(wj)}**\n💬 Mensajes: **{num(wm)}**")
        e.add_field(name="📆 Actividad mensual", value=f"🎙️ Voz: **{dur(mv)}**\n🚪 Entradas: **{num(mj)}**\n💬 Mensajes: **{num(mm)}**")
        e.add_field(name="🏛️ Histórico total", value=f"🎙️ Voz: **{dur(tv)}**\n🚪 Entradas: **{num(tj)}**\n💬 Mensajes: **{num(tm)}**")
        e.set_footer(text=f"Se actualiza solo cada 2 min · Hora de España · Voz y entradas contadas desde el "
                          f"{datetime.fromtimestamp(since, TZ).strftime('%d/%m/%Y')}")
        e.timestamp = datetime.fromtimestamp(now, TZ)
        return [
            ("summary", e),
            ("top_week", block(f"{GREEN} **Top 10 más activos de la semana**", top(week), week, "Nadie todavía esta semana.")),
            ("top_month", block("🏆 **Top 10 más activos del mes**", top(month), month, "Nadie todavía este mes.")),
            ("low_week", block(f"{RED} **Top 20 con menor actividad semanal**", bottom(week), week, "—")),
            ("low_month", block(f"{ORANGE} **Top 20 con menor actividad mensual**", bottom(month), month, "—")),
        ]

    # ------------------------------------------------ panel

    @tasks.loop(minutes=2)
    async def panel(self):
        try:
            await self.update_panel()
        except (discord.HTTPException, *NET_ERRORS) as e:
            log.warning("No pude actualizar el panel de actividad: %s", e)
        except Exception:
            log.exception("Fallo actualizando el panel de actividad")

    @panel.before_loop
    async def before_panel(self):
        await self.bot.wait_until_ready()
        while not self._started:
            await asyncio.sleep(5)
        if not await self.state("since"):
            await self.set_state("since", time.time())

    async def update_panel(self) -> None:
        channel = self.bot.get_channel(config.ACTIVITY_CHANNEL_ID)
        if not channel or not self.guild:
            return
        parts = await self.render()
        ids: dict[str, int] = await self.state("messages", {})
        none = discord.AllowedMentions.none()
        msgs = {}
        for key, _ in parts:
            if key in ids:
                msgs[key] = channel.get_partial_message(ids[key])
        if len(msgs) != len(parts):
            await self.repost(channel, parts)
            return
        for key, content in parts:
            sig = content
            if isinstance(content, discord.Embed):  # la hora del pie cambia siempre: no cuenta como cambio
                sig = json.dumps({k: v for k, v in content.to_dict().items() if k != "timestamp"}, sort_keys=True)
            if self._last.get(key) == sig:
                continue
            try:
                if isinstance(content, discord.Embed):
                    await msgs[key].edit(content=None, embed=content, allowed_mentions=none)
                else:
                    await msgs[key].edit(content=content, embed=None, allowed_mentions=none)
            except discord.NotFound:
                await self.repost(channel, parts)
                return
            self._last[key] = sig

    async def repost(self, channel, parts) -> None:
        """Publica el panel entero de cero (primera vez, o alguien borró un mensaje)."""
        old: dict[str, int] = await self.state("messages", {})
        for mid in old.values():
            try:
                await channel.get_partial_message(mid).delete()
            except discord.HTTPException:
                pass
        ids = {}
        none = discord.AllowedMentions.none()
        for key, content in parts:
            if isinstance(content, discord.Embed):
                m = await channel.send(embed=content, allowed_mentions=none, silent=True)
            else:
                m = await channel.send(content, allowed_mentions=none, silent=True)
            ids[key] = m.id
        await self.set_state("messages", ids)
        self._last.clear()
        log.info("Panel de actividad publicado en #%s", channel.name)


async def setup(bot):
    await bot.add_cog(Activity(bot))

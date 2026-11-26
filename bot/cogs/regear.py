"""Reequips: el dueño del servidor repone el equipo de quien muere en una actividad, con dinero del bote del gremio.

- Muertes que cuentan: las del kill feed (kill_events) de alguien que estaba apuntado con rol en una actividad cerrada,
  desde 10 min antes de empezar hasta WINDOW después. Se le reconoce por su personaje vinculado o, si no, porque el
  nombre con el que se apuntó coincide con el del personaje.
- También cuentan las muertes de gente del gremio vinculada que NO se apuntó pero murió en la misma pelea (BattleId de
  Albion) que alguien apuntado, durante la actividad: la API no dice la party de quien muere, esto es lo más parecido.
- El valor se calcula con el equipo exacto de la muerte (API de Albion) y los precios del mercado (Albion Data Project).
- Pagar: resta del saldo del bot (bote del gremio) y suma al de la persona. Se puede deshacer.
- Todo lo usa solo el dueño, desde la pestaña «Reequips» de la web.
"""
import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone

import aiohttp
import discord
from discord.ext import commands

from bot import config
from bot.cogs.events import albion

log = logging.getLogger("bot.regear")
WINDOW = 4 * 3600            # una muerte cuenta para la actividad hasta 4 h después de empezar
LOOKBACK = 30 * 24 * 3600    # pendientes de los últimos 30 días
PRICE_TTL = 3600             # los precios se guardan 1 h
PRICES_API = "https://europe.albion-online-data.com/api/v2/stats/prices/{}.json"
MARKETS = {"Caerleon", "Bridgewatch", "Martlock", "Lymhurst", "Fort Sterling", "Thetford", "Brecilien"}  # sin Mercado negro
SLOTS = (("MainHand", "Arma", True), ("OffHand", "Secundaria", True), ("Head", "Casco", True),
         ("Armor", "Pecho", True), ("Shoes", "Botas", True), ("Cape", "Capa", True),
         ("Bag", "Bolsa", False), ("Mount", "Montura", False), ("Potion", "Poción", False), ("Food", "Comida", False))
QUALITY = {1: "Normal", 2: "Buena", 3: "Notable", 4: "Sobresaliente", 5: "Obra maestra"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS regears (
    kill_event_id INTEGER PRIMARY KEY,       -- la muerte (kill_events.event_id)
    guild_id      INTEGER NOT NULL,
    user_id       INTEGER NOT NULL,
    victim        TEXT    NOT NULL,
    event_id      INTEGER,                   -- la actividad
    amount        INTEGER NOT NULL DEFAULT 0,
    items         TEXT    NOT NULL DEFAULT '[]',
    status        TEXT    NOT NULL,          -- paid | rejected
    by_id         INTEGER NOT NULL,
    at            REAL    NOT NULL
);
CREATE TABLE IF NOT EXISTS regear_cache (
    kill_event_id INTEGER PRIMARY KEY,
    equipment     TEXT    NOT NULL           -- JSON del equipo de la víctima (de la API de Albion)
);
CREATE TABLE IF NOT EXISTS market_prices (
    item    TEXT NOT NULL,
    quality INTEGER NOT NULL,
    price   INTEGER NOT NULL,                -- 0 = sin precio
    city    TEXT,
    at      REAL NOT NULL,
    PRIMARY KEY (item, quality)
);
"""


def fmt(n: int) -> str:
    return f"{int(n):,}".replace(",", ".")


def item_info(code: str) -> dict:
    """T5_MAIN_SPEAR@3 → nombre en español, tier 5.3."""
    m = re.match(r"^T(\d)_(.+?)(?:@(\d))?$", code)
    tier, fam, ench = (int(m[1]), m[2], int(m[3] or 0)) if m else (0, code, 0)
    data = albion()["items"]
    it = data.get(fam) or data.get(f"T{tier}_{fam}")  # consumibles van con el tier en el id
    name = it["n"] if it else fam.replace("_", " ").title()
    return {"name": name, "tier": f"T{tier}.{ench}" if tier else ""}


class Regear(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self.session: aiohttp.ClientSession | None = None
        self._lock = asyncio.Lock()

    async def cog_load(self):
        await self.db.conn.executescript(SCHEMA)
        await self.db.conn.commit()
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20),
                                             headers={"User-Agent": "los-vagabundos-discord-bot"})
        self._fill = asyncio.create_task(self.fill_battles())

    async def cog_unload(self):
        self._fill.cancel()
        await self.session.close()

    @property
    def economy(self):
        return self.bot.get_cog("Economy")

    # ------------------------------------------------ muertes que cuentan

    async def deaths(self, guild_id: int, kill_event_id: int | None = None) -> list[dict]:
        """Muertes en actividades (de los últimos 30 días), con quién, en qué actividad y si ya se decidió."""
        since = int(time.time()) - LOOKBACK
        rows = await self.db._all(
            "SELECT k.event_id AS kill_id, k.ts, k.victim, k.killer, k.killer_guild, k.victim_ip, k.fame, "
            "       r.user_id, r.name AS signed_name, r.role_name, r.build, e.id AS ev_id, e.title, e.start_ts "
            "FROM kill_events k "
            "JOIN events e ON e.guild_id = ? AND e.status = 'closed' AND e.split_skip = 0 "
            "     AND k.ts BETWEEN e.start_ts - 600 AND e.start_ts + ? "
            "JOIN event_roster r ON r.event_id = e.id AND r.role_idx >= 0 "
            "LEFT JOIN albion_links l ON l.user_id = r.user_id "
            "WHERE k.is_kill = 0 AND k.ts >= ? "
            "  AND (lower(l.name) = lower(k.victim) OR (l.name IS NULL AND lower(r.name) = lower(k.victim))) "
            + ("AND k.event_id = ? " if kill_event_id else "") +
            "ORDER BY k.ts DESC, e.start_ts DESC",
            (guild_id, WINDOW, since, *((kill_event_id,) if kill_event_id else ())))
        seen, out = set(), []
        for r in rows:  # si encaja en dos actividades, la que empezó más tarde
            if r["kill_id"] not in seen:
                seen.add(r["kill_id"])
                out.append({**r, "same_battle": False})
        for r in await self.battle_deaths(guild_id, since, kill_event_id):
            if r["kill_id"] not in seen:
                seen.add(r["kill_id"])
                out.append(r)
        out.sort(key=lambda r: -r["ts"])
        return out

    async def battle_deaths(self, guild_id: int, since: int, kill_event_id: int | None) -> list[dict]:
        """Muertes de gente del gremio (vinculada) que no estaba apuntada, en la misma pelea que alguien apuntado."""
        out = []
        events = await self.db._all(
            "SELECT id, title, start_ts FROM events WHERE guild_id = ? AND status = 'closed' AND split_skip = 0 "
            "AND start_ts >= ? ORDER BY start_ts DESC", (guild_id, since - WINDOW))
        for ev in events:
            roster = await self.db._all(
                "SELECT lower(COALESCE(l.name, r.name)) AS n FROM event_roster r "
                "LEFT JOIN albion_links l ON l.user_id = r.user_id WHERE r.event_id = ? AND r.role_idx >= 0", (ev["id"],))
            names = {x["n"] for x in roster}
            if not names:
                continue
            lo, hi = ev["start_ts"] - 600, ev["start_ts"] + WINDOW
            kills = await self.db._all(
                "SELECT is_kill, killer, victim, helpers, battle_id FROM kill_events "
                "WHERE ts BETWEEN ? AND ? AND battle_id IS NOT NULL", (lo, hi))
            battles = set()
            for k in kills:
                ours = [k["victim"]] if not k["is_kill"] else [k["killer"], *json.loads(k["helpers"] or "[]")]
                if any((n or "").lower() in names for n in ours):
                    battles.add(k["battle_id"])
            if not battles:
                continue
            marks = ",".join("?" * len(battles))
            for d in await self.db._all(
                    "SELECT k.event_id AS kill_id, k.ts, k.victim, k.killer, k.killer_guild, k.victim_ip, k.fame, "
                    "       l.user_id, l.name AS signed_name FROM kill_events k "
                    "JOIN albion_links l ON lower(l.name) = lower(k.victim) "
                    f"WHERE k.is_kill = 0 AND k.ts BETWEEN ? AND ? AND k.ts >= ? AND k.battle_id IN ({marks})"
                    + (" AND k.event_id = ?" if kill_event_id else ""),
                    (lo, hi, since, *battles, *((kill_event_id,) if kill_event_id else ()))):
                if d["victim"].lower() in names:
                    continue  # apuntado: ya sale por la consulta normal
                out.append({**d, "role_name": None, "build": None, "ev_id": ev["id"], "title": ev["title"],
                            "start_ts": ev["start_ts"], "same_battle": True})
        return out

    async def fill_battles(self, passes: int = 6, pause: float = 600) -> None:
        """Rellena la pelea (BattleId) de las muertes y kills de los últimos 30 días guardadas antes de tenerla.
        La API de Albion falla a menudo: lo que no sale se reintenta más tarde (hasta `passes` vueltas)."""
        await self.bot.wait_until_ready()
        for n in range(passes):
            if not await self._fill_pass() or n == passes - 1:
                return
            await asyncio.sleep(pause)

    async def _fill_pass(self) -> int:
        """Una vuelta; devuelve cuántas siguen sin pelea."""
        rows = await self.db._all("SELECT event_id FROM kill_events WHERE battle_id IS NULL AND ts >= ?",
                                  (int(time.time()) - LOOKBACK - WINDOW,))
        done = 0
        for r in rows:
            try:
                async with self.session.get(f"{config.ALBION_API}/events/{r['event_id']}") as resp:
                    if resp.status != 200:
                        await asyncio.sleep(2)
                        continue
                    data = await resp.json(content_type=None)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                await asyncio.sleep(2)
                continue
            await self.db.conn.execute("UPDATE kill_events SET battle_id = ? WHERE event_id = ?",
                                       (data.get("BattleId") or r["event_id"], r["event_id"]))
            done += 1
            if done % 25 == 0:
                await self.db.conn.commit()
            await asyncio.sleep(0.3)
        await self.db.conn.commit()
        if rows:
            log.info("Peleas rellenadas: %d de %d", done, len(rows))
        return len(rows) - done

    async def decided(self, guild_id: int) -> dict[int, dict]:
        return {r["kill_event_id"]: r for r in await self.db._all("SELECT * FROM regears WHERE guild_id = ?",
                                                                    (guild_id,))}

    # ------------------------------------------------ equipo y precios

    async def equipment(self, kill_id: int) -> dict:
        row = await self.db._one("SELECT equipment FROM regear_cache WHERE kill_event_id = ?", (kill_id,))
        if row:
            return json.loads(row["equipment"])
        async with self.session.get(f"{config.ALBION_API}/events/{kill_id}") as r:
            r.raise_for_status()
            data = await r.json(content_type=None)
        eq = (data.get("Victim") or {}).get("Equipment") or {}
        await self.db.conn.execute("INSERT OR REPLACE INTO regear_cache VALUES (?, ?)",
                                   (kill_id, json.dumps(eq, ensure_ascii=False)))
        await self.db.conn.commit()
        return eq

    async def prices(self, wanted: list[tuple[str, int]]) -> dict[tuple[str, int], dict]:
        """Precio más barato de venta en las ciudades (sin Mercado negro), de los últimos 7 días, para esa calidad
        o la más cercana por debajo. Se guarda 1 h."""
        now = time.time()
        out, missing = {}, set()
        for item, q in wanted:
            row = await self.db._one("SELECT price, city, at FROM market_prices WHERE item = ? AND quality = ?",
                                     (item, q))
            if row and now - row["at"] < PRICE_TTL:
                out[(item, q)] = {"price": row["price"], "city": row["city"]}
            else:
                missing.add(item)
        if missing:
            fresh: dict[tuple[str, int], tuple[int, str]] = {}
            try:
                url = PRICES_API.format(",".join(sorted(missing)))
                async with self.session.get(url, params={"locations": ",".join(sorted(MARKETS))}) as r:
                    r.raise_for_status()
                    data = await r.json(content_type=None)
                limit = datetime.now(timezone.utc).timestamp() - 7 * 86400
                for p in data:
                    if p["city"] not in MARKETS or not p["sell_price_min"]:
                        continue
                    try:
                        when = datetime.fromisoformat(p["sell_price_min_date"]).replace(tzinfo=timezone.utc).timestamp()
                    except ValueError:
                        continue
                    if when < limit:
                        continue
                    key = (p["item_id"], p["quality"])
                    if key not in fresh or p["sell_price_min"] < fresh[key][0]:
                        fresh[key] = (p["sell_price_min"], p["city"])
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
                log.warning("No pude consultar precios: %s", e)
                fresh = None
            if fresh is not None:
                for item, q in wanted:
                    if item not in missing:
                        continue
                    # misma calidad; si no hay, la más cercana por debajo; si no, cualquiera
                    cands = [fresh[(item, qq)] for qq in [q, *range(q - 1, 0, -1), *range(q + 1, 6)]
                             if (item, qq) in fresh]
                    price, city = cands[0] if cands else (0, None)
                    out[(item, q)] = {"price": price, "city": city}
                    await self.db.conn.execute("INSERT OR REPLACE INTO market_prices VALUES (?, ?, ?, ?, ?)",
                                               (item, q, price, city, now))
                await self.db.conn.commit()
        return out

    async def valuation(self, kill_id: int) -> list[dict]:
        eq = await self.equipment(kill_id)
        slots = [(key, label, on, eq.get(key)) for key, label, on in SLOTS if (eq.get(key) or {}).get("Type")]
        prices = await self.prices([(x["Type"], max(1, x.get("Quality") or 1)) for _, _, _, x in slots])
        out = []
        for key, label, on, x in slots:
            q = max(1, x.get("Quality") or 1)
            p = prices.get((x["Type"], q)) or {"price": 0, "city": None}
            count = max(1, x.get("Count") or 1)
            info = item_info(x["Type"])
            out.append({"slot": key, "label": label, "item": x["Type"], "name": info["name"], "tier": info["tier"],
                        "quality": QUALITY.get(q, ""), "count": count, "unit": p["price"],
                        "price": p["price"] * count, "city": p["city"], "on": on and p["price"] > 0})
        return out

    # ------------------------------------------------ pagar, rechazar, deshacer

    async def pay(self, guild: discord.Guild, owner: discord.Member, kill_id: int, amount: int,
                  items: list[str]) -> dict:
        async with self._lock:
            if await self.db._one("SELECT 1 FROM regears WHERE kill_event_id = ?", (kill_id,)):
                raise ValueError("Esa muerte ya tiene el reequip decidido.")
            death = next(iter(await self.deaths(guild.id, kill_id)), None)
            if not death:
                raise ValueError("Esa muerte ya no está en ninguna actividad.")
            if not 0 < amount <= 2_000_000_000:
                raise ValueError("Pon una cantidad mayor que 0.")
            reason = f"Reequip: {death['title']}"[:200]
            await self.economy.add(guild.id, self.bot.user.id, -amount, f"Reequip de {death['victim']}", owner.id,
                                   commit=False)
            await self.economy.add(guild.id, death["user_id"], amount, reason, owner.id, commit=False)
            await self.db.conn.execute(
                "INSERT INTO regears (kill_event_id, guild_id, user_id, victim, event_id, amount, items, status, by_id, at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, 'paid', ?, ?)",
                (kill_id, guild.id, death["user_id"], death["victim"], death["ev_id"], amount,
                 json.dumps(items[:20]), owner.id, time.time()))
            await self.db.conn.commit()
        log.info("Reequip de %s (%s) pagado por %s: %s", death["victim"], kill_id, owner, amount)
        dm = await self.notify(guild, death["user_id"], self.paid_embed(guild, death, kill_id, amount, items,
                                                                        await self.economy.balance(guild.id, death["user_id"])))
        return {"ok": True, "dm": dm}

    def paid_embed(self, guild: discord.Guild, death: dict, kill_id: int, amount: int, items: list[str],
                   balance: int) -> discord.Embed:
        e = discord.Embed(title="🛡️ Reequip pagado", color=0x2ECC71,
                          description=f"Se te ha pagado el reequip de tu muerte en **{death['title']}**. "
                                      "Ya lo tienes en tu saldo.")
        e.add_field(name="Cantidad", value=f"**{fmt(amount)}**")
        e.add_field(name="Tu saldo ahora", value=fmt(balance))
        e.add_field(name="Muerte", value=f"<t:{int(death['ts'])}:f> · [killboard](https://albiononline.com/killboard/kill/{kill_id})",
                    inline=False)
        names = []
        for it in items[:12]:
            info = item_info(it)
            names.append(f"{info['name']}" + (f" ({info['tier']})" if info.get("tier") else ""))
        if names:
            e.add_field(name="Equipo repuesto", value="\n".join(f"• {n}" for n in names)[:1024], inline=False)
        e.set_footer(text=f"{guild.name} · /bal en #balance para ver tu saldo")
        return e

    async def notify(self, guild: discord.Guild, user_id: int, embed: discord.Embed) -> bool:
        """MD a la persona. Devuelve si llegó (si tiene los MD cerrados, no llega)."""
        member = guild.get_member(user_id)
        if not member:
            try:
                member = await guild.fetch_member(user_id)
            except discord.HTTPException:
                member = None
        if not member:
            log.warning("Reequip: %s ya no está en el servidor, no le llega el MD", user_id)
            return False
        try:
            await member.send(embed=embed)
            return True
        except discord.HTTPException as e:
            log.warning("Reequip: no pude mandar MD a %s (%s): %s", member, user_id, e)
            return False

    async def reject(self, guild: discord.Guild, owner: discord.Member, kill_id: int) -> dict:
        async with self._lock:
            if await self.db._one("SELECT 1 FROM regears WHERE kill_event_id = ?", (kill_id,)):
                raise ValueError("Esa muerte ya tiene el reequip decidido.")
            death = next(iter(await self.deaths(guild.id, kill_id)), None)
            if not death:
                raise ValueError("Esa muerte ya no está en ninguna actividad.")
            await self.db.conn.execute(
                "INSERT INTO regears (kill_event_id, guild_id, user_id, victim, event_id, amount, status, by_id, at) "
                "VALUES (?, ?, ?, ?, ?, 0, 'rejected', ?, ?)",
                (kill_id, guild.id, death["user_id"], death["victim"], death["ev_id"], owner.id, time.time()))
            await self.db.conn.commit()
        return {"ok": True}

    async def undo(self, guild: discord.Guild, owner: discord.Member, kill_id: int) -> dict:
        """Pagado: devuelve el dinero al bote. Descartado: vuelve a pendientes."""
        async with self._lock:
            rg = await self.db._one("SELECT * FROM regears WHERE kill_event_id = ? AND guild_id = ?",
                                    (kill_id, guild.id))
            if not rg:
                raise ValueError("Ese reequip no existe.")
            if rg["status"] == "paid":
                await self.economy.add(guild.id, rg["user_id"], -rg["amount"], "Reequip deshecho", owner.id,
                                       commit=False)
                await self.economy.add(guild.id, self.bot.user.id, rg["amount"], f"Reequip deshecho ({rg['victim']})",
                                       owner.id, commit=False)
            await self.db.conn.execute("DELETE FROM regears WHERE kill_event_id = ?", (kill_id,))
            await self.db.conn.commit()
        if rg["status"] == "paid":
            ev = await self.db._one("SELECT title FROM events WHERE id = ?", (rg["event_id"],))
            e = discord.Embed(title="↩️ Reequip anulado", color=0xE67E22,
                              description=f"Se ha anulado el reequip de **{fmt(rg['amount'])}** de tu muerte en "
                                          f"**{ev['title'] if ev else 'la actividad'}**: se ha quitado de tu saldo.")
            e.set_footer(text=guild.name)
            await self.notify(guild, rg["user_id"], e)
        return {"ok": True}

    # ------------------------------------------------ resumen para la web

    async def overview(self, guild: discord.Guild) -> dict:
        decided = await self.decided(guild.id)
        pending, history = [], []
        for d in await self.deaths(guild.id):
            member = guild.get_member(d["user_id"])
            row = {"kill_id": d["kill_id"], "ts": d["ts"], "victim": d["victim"], "killer": d["killer"],
                   "killer_guild": d["killer_guild"], "ip": round(d["victim_ip"] or 0), "fame": d["fame"],
                   "user_id": str(d["user_id"]), "user": member.display_name if member else d["signed_name"],
                   "role": d["role_name"] or "no apuntado · misma pelea", "build": d["build"],
                   "same_battle": d["same_battle"], "event_id": d["ev_id"], "event": d["title"],
                   "event_ts": d["start_ts"], "killboard": f"https://albiononline.com/killboard/kill/{d['kill_id']}"}
            rg = decided.get(d["kill_id"])
            if rg:
                by = guild.get_member(rg["by_id"])
                history.append({**row, "status": rg["status"], "amount": rg["amount"], "at": rg["at"],
                                "by": by.display_name if by else ""})
            else:
                pending.append(row)
        history.sort(key=lambda r: -r["at"])
        bank = await self.economy.balance(guild.id, self.bot.user.id)
        paid_total = sum(r["amount"] for r in history if r["status"] == "paid")
        return {"pending": pending, "history": history[:100], "bank": bank, "paid_total": paid_total,
                "window_hours": WINDOW // 3600}


async def setup(bot):
    await bot.add_cog(Regear(bot))

"""Repartos (/split): el comando da un enlace a la página del reparto del evento, donde se gestiona todo.

En la página (bot/web.py → /api/split/event/<id>):
1. Bolsas e items.
2. Descuentos globales (los define el dueño en la pestaña Splits); se pueden desmarcar para este reparto.
3. Costes extra de este reparto (coste mapa, cuota caller…): fijos o % del neto; los cobra el creador o un jugador.
4. Jugadores: la lista final del evento; se puede quitar a quien no vino.
5. Lo que queda se reparte a partes iguales. Al pagar, el reparto queda «pendiente» CREDIT_DELAY (3 h) para
   poder revisarlo: no toca ningún saldo. Pasado ese tiempo (o con «Abonar ya» en la web) se suma al saldo de
   cada uno (cog Economy) en una sola transacción y pasa a «paid». Cancelar uno pendiente no toca saldos.
Cada evento se reparte una sola vez. Solo lo puede hacer el dueño del servidor.

Donar: el anuncio (en el hilo donde se hizo /split) lleva el botón «🎁 Donar mi parte al gremio». Quien cobró en ese
reparto pasa lo suyo al bote (saldo del bot). Si aún está en el margen de 3 h, la donación queda apuntada y se
aplica al abonarse. El dueño también puede marcar/quitar donaciones en la web.
"""
import asyncio
import json
import logging
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot import config

log = logging.getLogger("bot.split")
GOLD = 0xF1C40F
ON_LABEL = {"items": "items", "bags": "bolsas", "total": "total"}
CREDIT_DELAY = 3 * 3600   # margen para revisar el reparto antes de que llegue a los saldos

SCHEMA = """
CREATE TABLE IF NOT EXISTS split_donations (
    split_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    amount   INTEGER NOT NULL,
    at       REAL    NOT NULL,
    PRIMARY KEY (split_id, user_id)
);
CREATE TABLE IF NOT EXISTS split_settings (
    guild_id  INTEGER PRIMARY KEY,
    discounts TEXT NOT NULL DEFAULT '[]'   -- [{"name","percent","on": "items|bags|total"}]
);
"""


def fmt(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def parse_amount(text: str) -> int | None:
    """Acepta 1500000, 1.500.000, 1,5m, 300k, 2b…"""
    s = str(text).strip().lower().replace(" ", "")
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)([kmb])", s)
    if m:
        return int(float(m[1].replace(",", ".")) * {"k": 10**3, "m": 10**6, "b": 10**9}[m[2]])
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+|\d+", s):
        return int(re.sub(r"[.,]", "", s))
    return None


def apply_discounts(bags: int, items: int, discounts: list[dict]) -> dict:
    """Bruto → neto. Primero los descuentos de bolsas y de items; los de «total» van sobre lo que queda.
    Cada descuento se calcula sobre su base (no se encadenan entre sí)."""
    lines = []
    net = {"bags": bags, "items": items}
    for on in ("bags", "items"):
        base = net[on]
        for d in (d for d in discounts if d["on"] == on):
            cut = int(base * d["percent"] / 100)
            net[on] -= cut
            lines.append({"name": d["name"], "percent": d["percent"], "on": on, "amount": cut})
    subtotal = net["bags"] + net["items"]
    total = subtotal
    for d in (d for d in discounts if d["on"] == "total"):
        cut = int(subtotal * d["percent"] / 100)
        total -= cut
        lines.append({"name": d["name"], "percent": d["percent"], "on": "total", "amount": cut})
    return {"bags": bags, "items": items, "gross": bags + items, "discounts": lines, "net": max(total, 0)}


def compute_split(total: int, players: list[dict], extras: list[dict], creator_id: int,
                  creator_name: str, bonus: list[dict] | None = None) -> dict:
    """Neto → costes adicionales (fijos) → el resto se reparte por partes.
    extras[]: {name, value, to: "creator" | user_id}. bonus[]: {to: user_id, percent}: ese jugador cobra
    (1 + percent/100) partes; sale del mismo bote, así que los demás cobran un poco menos."""
    if not players:
        raise ValueError("No hay jugadores para repartir.")
    payouts, extra_lines, extras_total = [], [], 0
    by_id = {str(p["user_id"]): p for p in players}
    for ex in extras:
        amount = ex["value"] if ex.get("kind", "fixed") == "fixed" else int(total * ex["value"] / 100)
        if ex["to"] == "creator":
            uid, name = creator_id, creator_name
        elif str(ex["to"]) in by_id:
            uid, name = by_id[str(ex["to"])]["user_id"], by_id[str(ex["to"])]["name"]
        else:
            raise ValueError(f"{ex['name']}: quien lo cobra ya no está en el reparto.")
        payouts.append({"user_id": uid, "name": name, "amount": amount, "concept": ex["name"]})
        extras_total += amount
        qty = int(ex.get("qty") or 1)
        label = f"{ex['name']} ({fmt(ex['unit'])} × {qty})" if qty > 1 and ex.get("unit") else ex["name"]
        extra_lines.append((label, amount, name))
    pot = total - extras_total
    if pot < 0:
        raise ValueError(f"Los costes adicionales ({fmt(extras_total)}) son más que el neto ({fmt(total)}).")

    pct = {}
    for b in bonus or []:
        if str(b["to"]) not in by_id:
            raise ValueError("Una persona con % extra ya no está en el reparto.")
        pct[str(b["to"])] = pct.get(str(b["to"]), 0) + b["percent"]
    weight = len(players) + sum(pct.values()) / 100
    unit = pot / weight                       # una parte normal
    per = int(unit)
    bonus_lines, paid = [], 0
    for p in players:
        payouts.append({"user_id": p["user_id"], "name": p["name"], "amount": per, "concept": "Parte"})
        paid += per
        if str(p["user_id"]) in pct:
            extra = int(unit * pct[str(p["user_id"])] / 100)
            payouts.append({"user_id": p["user_id"], "name": p["name"], "amount": extra,
                            "concept": f"Extra {pct[str(p['user_id'])]:g} %"})
            bonus_lines.append((p["name"], pct[str(p["user_id"])], extra))
            paid += extra
    return {"total": total, "extras": extra_lines, "bonus": bonus_lines, "pot": pot, "per": per,
            "leftover": pot - paid, "players": players, "payouts": [p for p in payouts if p["amount"] > 0]}


def split_embed(ev: dict, s: dict, title: str) -> discord.Embed:
    e = discord.Embed(title=f"{title} · {ev['title']}"[:256], color=GOLD)
    g = s["gross"]
    e.add_field(name="👜 Bolsas", value=fmt(g["bags"]), inline=True)
    e.add_field(name="🎒 Items", value=fmt(g["items"]), inline=True)
    e.add_field(name="🧮 Bruto", value=fmt(g["gross"]), inline=True)
    if s.get("buyer"):
        e.add_field(name="🛒 Compra el loot", value=s["buyer"]["name"], inline=False)
    if g["discounts"]:
        lines = [f"• **{d['name']}** ({d['percent']:g} % de {ON_LABEL[d['on']]}): −{fmt(d['amount'])}"
                 for d in g["discounts"]]
        e.add_field(name="🏷️ Descuentos", value="\n".join(lines)[:1024], inline=False)
    e.add_field(name="💰 Neto", value=f"**{fmt(s['total'])}**", inline=True)
    e.add_field(name="👥 Jugadores", value=str(len(s["players"])), inline=True)
    e.add_field(name="🪙 Parte normal" if s.get("bonus") else "🪙 Cada uno", value=f"**{fmt(s['per'])}**", inline=True)
    if s["extras"]:
        lines = [f"• **{label}**: {fmt(amount)} → {who}" for label, amount, who in s["extras"]]
        e.add_field(name="🧾 Coste adicional", value="\n".join(lines)[:1024], inline=False)
    if s.get("bonus"):
        lines = [f"• **{discord.utils.escape_markdown(name)}** +{p:g} % → +{fmt(amount)}" for name, p, amount in s["bonus"]]
        e.add_field(name="➕ % extra", value="\n".join(lines)[:1024], inline=False)
    players = "\n".join(f"{discord.utils.escape_markdown(p['name'])} · {p['role_name']}" for p in s["players"])
    e.add_field(name=f"📋 Reparto ({fmt(s['pot'])})", value=players[:1024], inline=False)
    if s["leftover"]:
        e.set_footer(text=f"Sobran {fmt(s['leftover'])} por redondeo (no se pagan)")
    return e


class DonateButton(discord.ui.DynamicItem[discord.ui.Button], template=r"split:donate:(?P<sid>\d+)"):
    def __init__(self, split_id: int):
        self.split_id = split_id
        super().__init__(discord.ui.Button(label="Donar mi parte al gremio", emoji="🎁",
                                           style=discord.ButtonStyle.secondary, custom_id=f"split:donate:{split_id}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["sid"]))

    async def callback(self, interaction: discord.Interaction):
        cog: "Split" = interaction.client.get_cog("Split")
        try:
            amount = await cog.donation_amount(self.split_id, interaction.user.id)
        except ValueError as e:
            return await interaction.response.send_message(str(e), ephemeral=True)
        view = discord.ui.View(timeout=120)
        ok = discord.ui.Button(label=f"Sí, donar {fmt(amount)}", style=discord.ButtonStyle.success, emoji="🎁")

        async def confirm(i: discord.Interaction):
            try:
                done, pending = await cog.donate(self.split_id, i.user.id, i.user)
            except ValueError as e:
                return await i.response.edit_message(content=str(e), view=None)
            await i.response.edit_message(
                content=f"🎁 Gracias: **{fmt(done)}** para el gremio."
                        + (" Se aplicará cuando se abone el reparto." if pending else " Ya está quitado de tu saldo."),
                view=None)
            try:
                await i.channel.send(f"🎁 {i.user.mention} dona su parte (**{fmt(done)}**) al gremio. ¡Gracias!",
                                     allowed_mentions=discord.AllowedMentions.none())
            except (discord.HTTPException, AttributeError):
                pass
        ok.callback = confirm
        view.add_item(ok)
        await interaction.response.send_message(
            f"¿Donar al gremio todo lo que cobras en este reparto (**{fmt(amount)}**)? Va al bote del gremio.",
            view=view, ephemeral=True)


def donate_view(split_id: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(DonateButton(split_id))
    return view


class Split(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self._lock = asyncio.Lock()

    @property
    def events(self):
        return self.bot.get_cog("Events")

    async def cog_load(self):
        await self.db.conn.executescript(SCHEMA)
        async with self.db.conn.execute("PRAGMA table_info(event_splits)") as cur:
            cols = {r["name"] for r in await cur.fetchall()}
        for col, decl in (("bags", "INTEGER"), ("items", "INTEGER"), ("discounts", "TEXT"), ("extras", "TEXT"),
                          ("message_id", "INTEGER"), ("message_channel", "INTEGER"),
                          ("buyer_id", "INTEGER"), ("buyer_name", "TEXT"),
                          ("undone_at", "REAL"), ("undone_by", "INTEGER"), ("credit_at", "REAL"), ("credited_at", "REAL"),
                          ("request", "TEXT"),  # lo que se rellenó en la página: al cancelar se recarga para modificarlo
                          ("donate_button", "INTEGER NOT NULL DEFAULT 0")):
            if col not in cols:
                await self.db.conn.execute(f"ALTER TABLE event_splits ADD COLUMN {col} {decl}")
        async with self.db.conn.execute("PRAGMA table_info(events)") as cur:
            if "split_thread" not in {r["name"] for r in await cur.fetchall()}:
                await self.db.conn.execute("ALTER TABLE events ADD COLUMN split_thread INTEGER")
        await self.db.conn.commit()
        self.bot.add_dynamic_items(DonateButton)
        asyncio.create_task(self.add_donate_buttons())
        self.credit_due.start()

    async def cog_unload(self):
        self.bot.remove_dynamic_items(DonateButton)
        self.credit_due.cancel()

    @tasks.loop(minutes=1)
    async def credit_due(self):
        """Abona los repartos pendientes cuyo margen ya pasó (también los que vencieron con el bot apagado)."""
        rows = await self.db._all("SELECT id FROM event_splits WHERE status = 'pending' AND credit_at <= ? ORDER BY id",
                                  (discord.utils.utcnow().timestamp(),))
        for r in rows:
            try:
                await self.credit(r["id"])
            except Exception:
                log.exception("No pude abonar el reparto %s", r["id"])

    @credit_due.before_loop
    async def _before_credit(self):
        await self.bot.wait_until_ready()

    async def add_donate_buttons(self) -> None:
        """Pone el botón de donar a los anuncios de repartos activos (pendientes o abonados) que aún no lo tienen."""
        await self.bot.wait_until_ready()
        rows = await self.db._all("SELECT id, message_id, message_channel FROM event_splits WHERE donate_button = 0 "
                                  "AND status IN ('pending', 'paid') AND message_id IS NOT NULL")
        for sp in rows:
            channel = await self.fetch(sp["message_channel"])
            try:
                if channel:
                    await channel.get_partial_message(sp["message_id"]).edit(view=donate_view(sp["id"]))
            except discord.HTTPException as e:
                log.info("No pude poner el botón de donar al reparto %s: %s", sp["id"], e)
                continue
            await self.db.conn.execute("UPDATE event_splits SET donate_button = 1 WHERE id = ?", (sp["id"],))
        await self.db.conn.commit()
        if rows:
            log.info("Botón de donar puesto en %d anuncios de reparto", len(rows))

    # ------------------------------------------------ donar la parte al gremio

    async def donation_amount(self, split_id: int, user_id: int) -> int:
        sp = await self.db._one("SELECT status FROM event_splits WHERE id = ?", (split_id,))
        if not sp or sp["status"] not in ("paid", "pending"):
            raise ValueError("Ese reparto ya no está activo.")
        if user_id == self.bot.user.id:
            raise ValueError("No.")
        if await self.db._one("SELECT 1 FROM split_donations WHERE split_id = ? AND user_id = ?", (split_id, user_id)):
            raise ValueError("Esa parte ya está donada.")
        row = await self.db._one("SELECT SUM(amount) AS a FROM event_payouts WHERE split_id = ? AND user_id = ? AND ok = 1",
                                 (split_id, user_id))
        amount = row["a"] or 0
        if amount <= 0:
            raise ValueError("No cobras nada en este reparto.")
        return amount

    async def donate(self, split_id: int, user_id: int, by: discord.Member) -> tuple[int, bool]:
        """Alguien dona lo que cobró en este reparto (lo pulsa él o lo marca el dueño). Abonado: pasa ya de su saldo
        al bote. Pendiente: queda apuntado y se aplica al abonarse. Devuelve (cantidad, pendiente)."""
        eco = self.bot.get_cog("Economy")
        async with self._lock:
            amount = await self.donation_amount(split_id, user_id)
            sp = await self.db._one("SELECT s.*, e.title, e.guild_id FROM event_splits s JOIN events e "
                                    "ON e.id = s.event_id WHERE s.id = ?", (split_id,))
            if sp["guild_id"] != by.guild.id:
                raise ValueError("Ese reparto no existe.")
            pending = sp["status"] == "pending"
            if not pending:
                if await eco.balance(sp["guild_id"], user_id) < amount:
                    raise ValueError("Ese dinero ya no está en el saldo (¿ya se cobró en el juego?).")
                await self._move_donation(sp, user_id, amount, by.id)
            await self.db.conn.execute("INSERT INTO split_donations VALUES (?, ?, ?, ?)",
                                       (split_id, user_id, amount, discord.utils.utcnow().timestamp()))
            await self.db.conn.commit()
        log.info("%s: %s dona %s del reparto %s%s", by, user_id, amount, split_id, " (al abonarse)" if pending else "")
        return amount, pending

    async def _move_donation(self, sp: dict, user_id: int, amount: int, by_id: int | None) -> None:
        eco = self.bot.get_cog("Economy")
        guild = self.bot.get_guild(sp["guild_id"])
        member = guild and guild.get_member(user_id)
        who = member.display_name if member else str(user_id)
        await eco.add(sp["guild_id"], user_id, -amount, f"Donación al gremio · {sp['title']}", by_id, commit=False)
        await eco.add(sp["guild_id"], self.bot.user.id, amount, f"Donación de {who} · {sp['title']}", by_id,
                      commit=False)

    async def undonate(self, split_id: int, user_id: int, by: discord.Member) -> int:
        eco = self.bot.get_cog("Economy")
        async with self._lock:
            d = await self.db._one("SELECT d.*, e.title, e.guild_id, s.status FROM split_donations d JOIN event_splits s "
                                   "ON s.id = d.split_id JOIN events e ON e.id = s.event_id "
                                   "WHERE d.split_id = ? AND d.user_id = ?", (split_id, user_id))
            if not d or d["guild_id"] != by.guild.id:
                raise ValueError("Esa donación no existe.")
            if d["status"] != "pending":  # pendiente: aún no se movió nada
                await eco.add(d["guild_id"], self.bot.user.id, -d["amount"], f"Donación anulada · {d['title']}", by.id,
                              commit=False)
                await eco.add(d["guild_id"], user_id, d["amount"], f"Donación anulada · {d['title']}", by.id,
                              commit=False)
            await self.db.conn.execute("DELETE FROM split_donations WHERE split_id = ? AND user_id = ?",
                                       (split_id, user_id))
            await self.db.conn.commit()
        return d["amount"]

    # ------------------------------------------------ descuentos globales

    async def get_discounts(self, guild_id: int) -> list[dict]:
        row = await self.db._one("SELECT discounts FROM split_settings WHERE guild_id = ?", (guild_id,))
        return json.loads(row["discounts"]) if row else []

    async def set_discounts(self, guild_id: int, discounts: list[dict]) -> None:
        await self.db.conn.execute(
            "INSERT INTO split_settings (guild_id, discounts) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET discounts = excluded.discounts",
            (guild_id, json.dumps(discounts, ensure_ascii=False)))
        await self.db.conn.commit()

    # ------------------------------------------------ cálculo a partir de lo que manda la página

    async def build(self, ev: dict, req: dict) -> dict:
        """req: {bags, items, discounts: [nombres activos], extras: [...], exclude: [user_ids], add: [user_ids]}.
        Devuelve el desglose; ValueError con un mensaje para la persona si algo no cuadra."""
        def amount(key, label):
            raw = str(req.get(key) or "0").strip()
            n = 0 if raw in ("", "0") else parse_amount(raw)
            if n is None or n < 0 or n > 10**13:
                raise ValueError(f"No entendí la cantidad de {label}. Ej.: 1500000, 1.5m, 300k.")
            return n
        bags, items = amount("bags", "bolsas"), amount("items", "items")
        keep = ("bags", "items", "discounts", "exclude", "add", "buyer", "extras", "bonus")
        request = {k: req.get(k) for k in keep if req.get(k) is not None}
        if bags + items <= 0:
            raise ValueError("Pon la plata de las bolsas y/o el valor de los items.")

        active = set(req.get("discounts") or [])
        discounts = [d for d in await self.get_discounts(ev["guild_id"]) if d["name"] in active]
        gross = apply_discounts(bags, items, discounts)
        if gross["net"] <= 0:
            raise ValueError("Después de los descuentos no queda nada que repartir.")

        exclude = {str(u) for u in req.get("exclude") or []}
        players = [p for p in await self.db.roster(ev["id"]) if str(p["user_id"]) not in exclude]
        # gente que no se apuntó al evento pero fue (se añade desde la página)
        have = {str(p["user_id"]) for p in await self.db.roster(ev["id"])}
        for uid in list(dict.fromkeys(str(u) for u in req.get("add") or []))[:50]:
            if uid in have or uid in exclude:
                continue
            m = await self.events.member(int(uid)) if uid.isdecimal() else None
            if not m or m.bot:
                raise ValueError("Uno de los jugadores añadidos ya no está en el servidor.")
            players.append({"user_id": m.id, "name": m.display_name, "role_name": "Añadido"})

        extras = []
        for ex in (req.get("extras") or [])[:10]:
            name = str(ex.get("name") or "").strip()[:40] or "Coste adicional"
            raw = str(ex.get("value") or "0").strip()
            value = 0 if raw in ("", "0") else parse_amount(raw)
            if value is None:
                raise ValueError(f"{name}: no entendí la cantidad. Ej.: 300k, 1.5m.")
            if value == 0:
                continue  # sin cantidad todavía: no cuenta (no es un error)
            try:
                qty = int(str(ex.get("qty") or "1").strip() or 1)
            except ValueError:
                raise ValueError(f"{name}: las veces tienen que ser un número entero.") from None
            if not 1 <= qty <= 1000:
                raise ValueError(f"{name}: las veces van de 1 a 1000.")
            extras.append({"name": name, "kind": "fixed", "value": value * qty, "unit": value, "qty": qty,
                           "to": str(ex.get("to") or "creator")})

        bonus, seen = [], set()
        for b in (req.get("bonus") or [])[:10]:
            to = str(b.get("to") or "")
            try:
                p = round(float(str(b.get("percent") or "0").replace(",", ".").replace("%", "")), 2)
            except ValueError:
                raise ValueError("% extra: pon un porcentaje (10, 25…).") from None
            if p == 0 or not to:
                continue  # fila sin terminar (sin persona o al 0 %): no cuenta
            if not 0 < p <= 200:
                raise ValueError("% extra: el porcentaje va de 0 a 200.")
            if to in seen:
                raise ValueError("% extra: has puesto a la misma persona dos veces.")
            seen.add(to)
            bonus.append({"to": to, "percent": p})

        creator = await self.events.member(ev["creator_id"])
        s = compute_split(gross["net"], players, extras, ev["creator_id"],
                          creator.display_name if creator else "Creador", bonus)
        s["gross"] = gross
        s["extras_in"] = extras + [{"kind": "bonus", **b} for b in bonus]
        # quién compra el loot: el gremio (lo descontado va al bote, saldo del bot) o una persona (no va a nadie)
        buyer = str(req.get("buyer") or "guild")
        if buyer == "guild":
            s["buyer"] = {"id": None, "name": "Gremio"}
        else:
            m = await self.events.member(int(buyer)) if buyer.isdecimal() else None
            if not m or m.bot:
                raise ValueError("Quien compra el loot ya no está en el servidor.")
            s["buyer"] = {"id": m.id, "name": m.display_name}
        s["request"] = request
        return s

    # ------------------------------------------------ pago (lo llama la página)

    async def pay(self, ev: dict, s: dict, by: discord.Member) -> None:
        eco = self.bot.get_cog("Economy")
        async with self._lock:
            if await self.db.split_of(ev["id"]):
                raise ValueError("Ese evento ya se repartió.")
            # no se toca ningún saldo: queda pendiente CREDIT_DELAY y luego credit() lo abona
            payouts = [{**p, "ok": 1, "error": None} for p in s["payouts"]]
            cut = self.discount_cut(s)
            if cut:  # lo descontado irá al saldo del bot (bote del gremio); al deshacer se resta como un pago más
                payouts.append({"user_id": self.bot.user.id, "name": self.bot.user.display_name, "amount": cut,
                                "concept": "Descuentos", "ok": 1, "error": None})
            credit_at = discord.utils.utcnow().timestamp() + CREDIT_DELAY
            sid = await self.db.save_split(ev["id"], s["total"], s["per"], s["leftover"], by.id, "pending", payouts)
            g = s["gross"]
            await self.db.conn.execute(
                "UPDATE event_splits SET bags = ?, items = ?, discounts = ?, extras = ?, buyer_id = ?, buyer_name = ?, "
                "credit_at = ?, request = ? WHERE id = ?",
                (g["bags"], g["items"], json.dumps(g["discounts"], ensure_ascii=False),
                 json.dumps(s["extras_in"], ensure_ascii=False), s["buyer"]["id"], s["buyer"]["name"], credit_at,
                 json.dumps(s.get("request") or {}, ensure_ascii=False), sid))
            await self.db.conn.commit()
            s["credit_at"] = int(credit_at)
        log.info("Reparto del evento %s por %s: %d pagos, se abona el %s", ev["id"], by, len(payouts), int(credit_at))

        await self.announce(ev, s, by, sid)

    async def credit(self, split_id: int, by: discord.Member | None = None) -> bool:
        """Suma a los saldos un reparto pendiente. Todo en una transacción, y solo si sigue pendiente
        (no se abona dos veces aunque coincidan el bucle y «Abonar ya»). Devuelve True si lo abonó."""
        eco = self.bot.get_cog("Economy")
        async with self._lock:
            sp = await self.db._one("SELECT s.*, e.title, e.guild_id FROM event_splits s JOIN events e ON e.id = s.event_id "
                                    "WHERE s.id = ?", (split_id,))
            if not sp or (by and sp["guild_id"] != by.guild.id):
                raise ValueError("Ese reparto no existe.")
            if sp["status"] != "pending":
                return False
            reason = f"Reparto evento #{sp['event_id']} {sp['title']}"
            pays = await self.db._all("SELECT * FROM event_payouts WHERE split_id = ? AND ok = 1", (split_id,))
            for p in pays:
                await eco.add(sp["guild_id"], p["user_id"], p["amount"],
                              reason if p["concept"] == "Parte" else f"{p['concept']} · {reason}",
                              by.id if by else sp["created_by"], commit=False)
            for d in await self.db._all("SELECT * FROM split_donations WHERE split_id = ?", (split_id,)):
                await self._move_donation(sp, d["user_id"], d["amount"], by.id if by else sp["created_by"])
            await self.db.conn.execute("UPDATE event_splits SET status = 'paid', credited_at = ? WHERE id = ?",
                                       (discord.utils.utcnow().timestamp(), split_id))
            await self.db.conn.commit()
        log.info("Reparto %s (evento %s) abonado%s: %d pagos", split_id, sp["event_id"], f" por {by}" if by else "", len(pays))
        channel = await self.fetch(sp["message_channel"])
        if channel and sp["message_id"]:
            msg = channel.get_partial_message(sp["message_id"])
            try:
                await msg.reply(f"✅ **Reparto de {sp['title']} abonado**: ya está en vuestro saldo (míralo con /bal).",
                                mention_author=False, allowed_mentions=discord.AllowedMentions.none())
                await msg.remove_reaction("⏳", self.bot.user)
                await msg.add_reaction("✅")
            except discord.HTTPException as e:
                log.info("No pude avisar del abono del reparto %s: %s", split_id, e)
        return True

    @staticmethod
    def discount_cut(s: dict) -> int:
        """Lo que va al bote del gremio: lo descontado, solo si compra el gremio."""
        if (s.get("buyer") or {}).get("id"):
            return 0  # lo compra una persona: el descuento es solo una rebaja del loot, no va a nadie
        return sum(d["amount"] for d in s["gross"]["discounts"])

    async def undo(self, split_id: int, by: discord.Member) -> dict:
        """Deshace un reparto: resta a cada uno lo que cobró, lo marca como deshecho (queda en el registro)
        y el evento se puede volver a repartir. Devuelve el reparto."""
        eco = self.bot.get_cog("Economy")
        async with self._lock:
            sp = await self.db._one("SELECT s.*, e.title, e.guild_id FROM event_splits s JOIN events e ON e.id = s.event_id "
                                    "WHERE s.id = ?", (split_id,))
            if not sp or sp["guild_id"] != by.guild.id:
                raise ValueError("Ese reparto no existe.")
            if sp["status"] not in ("paid", "pending"):
                raise ValueError("Ese reparto ya está deshecho.")
            pending = sp["status"] == "pending"
            pays = await self.db._all("SELECT * FROM event_payouts WHERE split_id = ? AND ok = 1", (split_id,))
            reason = f"Deshecho reparto evento #{sp['event_id']} {sp['title']}"
            for d in ([] if pending else await self.db._all("SELECT * FROM split_donations WHERE split_id = ?", (split_id,))):
                # lo donado vuelve primero del bote a la persona, y luego se le quita como al resto
                await eco.add(sp["guild_id"], self.bot.user.id, -d["amount"], f"Donación anulada · {reason}", by.id,
                              commit=False)
                await eco.add(sp["guild_id"], d["user_id"], d["amount"], f"Donación anulada · {reason}", by.id,
                              commit=False)
            await self.db.conn.execute("DELETE FROM split_donations WHERE split_id = ?", (split_id,))
            for p in ([] if pending else pays):  # pendiente: aún no se sumó nada, no hay nada que quitar
                await eco.add(sp["guild_id"], p["user_id"], -p["amount"], reason, by.id, commit=False)
            await self.db.conn.execute("UPDATE event_splits SET status = 'undone', undone_at = ?, undone_by = ? WHERE id = ?",
                                       (discord.utils.utcnow().timestamp(), by.id, split_id))
            await self.db.conn.commit()
        log.info("Reparto %s (evento %s) deshecho por %s", split_id, sp["event_id"], by)

        totals: dict[int, int] = {}
        for p in pays:
            if p["user_id"] != self.bot.user.id:  # al bot no se le menciona
                totals[p["user_id"]] = totals.get(p["user_id"], 0) + p["amount"]
        channel = await self.fetch(sp["message_channel"]) or self.bot.get_channel(config.SPLITS_CHANNEL_ID)
        if channel:
            lines = [f"<@{uid}> −{fmt(a)}" for uid, a in sorted(totals.items(), key=lambda x: -x[1])]
            ref = discord.MessageReference(message_id=sp["message_id"], channel_id=channel.id,
                                           fail_if_not_exists=False) if sp["message_id"] else None
            try:
                await channel.send((f"↩️ **Reparto de {sp['title']} cancelado** por {by.mention} antes de abonarse: "
                                    "no se suma nada a vuestro saldo.\n" + "\n".join(l.replace("−", "") for l in lines)
                                    if pending else
                                    f"↩️ **Reparto de {sp['title']} deshecho** por {by.mention}: "
                                    "se ha quitado de vuestro saldo.\n" + "\n".join(lines))[:2000], reference=ref,
                                   allowed_mentions=discord.AllowedMentions(users=[discord.Object(u) for u in totals],
                                                                            everyone=False, roles=False))
            except discord.HTTPException as e:
                log.warning("No pude anunciar que se deshizo el reparto %s: %s", split_id, e)
            await self.tick(channel, remove=True)
        return sp

    # ------------------------------------------------ hilo del anuncio

    async def fetch(self, channel_id: int | None):
        """Canal o hilo por id, aunque esté archivado (esos no están en la caché). None si ya no existe."""
        if not channel_id:
            return None
        try:
            return await self.bot.fetch_channel(channel_id)
        except discord.HTTPException:
            return None

    async def destination(self, ev: dict):
        """Dónde va el anuncio: el hilo donde se hizo /split; sin hilo (o si ya no existe), SPLITS_CHANNEL_ID o el canal de la actividad."""
        t = await self.fetch(ev["split_thread"])
        return t if isinstance(t, discord.Thread) else self.bot.get_channel(config.SPLITS_CHANNEL_ID or ev["channel_id"])

    async def destination_name(self, ev: dict) -> str:
        target = await self.destination(ev)
        if isinstance(target, discord.Thread):
            return f"el hilo «{target.name}»"
        return f"#{target.name}" if target else "el canal de la actividad"

    async def tick(self, target, remove: bool = False) -> None:
        """✅ en el mensaje de #splits que abrió el hilo (comparte id con él), para ver desde el canal qué
        hilos están repartidos. Si el hilo no nació de un mensaje, no hay nada que marcar."""
        if not isinstance(target, discord.Thread) or not target.parent:
            return
        start = target.parent.get_partial_message(target.id)
        try:
            await (start.remove_reaction("✅", self.bot.user) if remove else start.add_reaction("✅"))
        except discord.HTTPException:
            pass

    async def announce(self, ev: dict, s: dict, by: discord.Member, split_id: int | None = None) -> None:
        """Anuncio mencionando a todos los que han cobrado, con lo que se suma a cada uno."""
        channel = await self.destination(ev)
        if not channel:
            log.warning("No encuentro el canal de splits para anunciar el evento %s", ev["id"])
            return
        totals: dict[int, int] = {}
        for p in s["payouts"]:
            totals[p["user_id"]] = totals.get(p["user_id"], 0) + p["amount"]
        lines = [f"<@{uid}> +{fmt(amount)}" for uid, amount in sorted(totals.items(), key=lambda x: -x[1])]
        when = s.get("credit_at")
        content = (f"💰 **Reparto de {ev['title']}** · se sumará a vuestro saldo <t:{when}:R> (<t:{when}:f>), "
                   "tras el margen de revisión:\n" if when else
                   f"💰 **Reparto de {ev['title']}** · se ha sumado a vuestro saldo (míralo con /bal):\n") + "\n".join(lines)
        embed = split_embed(ev, s, "💰 Reparto hecho")
        desc = f"Repartido por {by.mention}. {'Parte normal' if s.get('bonus') else 'Cada uno recibe'}: **{fmt(s['per'])}**."
        if ev["message_id"]:
            desc += f"\n[Ver el evento](https://discord.com/channels/{ev['guild_id']}/{ev['channel_id']}/{ev['message_id']})"
        if self.discount_cut(s):
            desc += f"\nDescuentos (**{fmt(self.discount_cut(s))}**) → bote del gremio (saldo de {self.bot.user.mention})."
        embed.description = desc
        try:
            msg = await channel.send(content[:2000], embed=embed, view=donate_view(split_id) if split_id else None,
                                     allowed_mentions=discord.AllowedMentions(users=[discord.Object(u) for u in totals],
                                                                              everyone=False, roles=False))
            try:
                await msg.add_reaction("⏳" if when else "✅")  # ⏳ → ✅ cuando se abona
            except (discord.HTTPException, AttributeError):
                pass
            await self.tick(channel)
            if split_id and getattr(msg, "id", None):
                await self.db.conn.execute("UPDATE event_splits SET message_id = ?, message_channel = ?, donate_button = 1 "
                                           "WHERE id = ?",
                                           (msg.id, channel.id, split_id))
                await self.db.conn.commit()
        except discord.HTTPException as e:
            log.warning("No pude anunciar el reparto del evento %s: %s", ev["id"], e)

    # ------------------------------------------------ comando: da el enlace a la página

    async def evento_autocomplete(self, interaction: discord.Interaction, current: str):
        tz = ZoneInfo(config.TIMEZONE)
        since = int(discord.utils.utcnow().timestamp()) - 30 * 24 * 3600
        out = []
        for ev in await self.db.splittable_events(interaction.guild_id, since):
            when = datetime.fromtimestamp(ev["start_ts"], tz).strftime("%d/%m %H:%M")
            label = f"{ev['title']} · {when} (#{ev['id']})"
            if current.lower() in label.lower():
                out.append(app_commands.Choice(name=label[:100], value=ev["id"]))
        return out[:25]

    @app_commands.command(name="split", description="Abre la página para repartir el botín de un evento")
    @app_commands.describe(evento="Evento creado con el bot (ya terminado)")
    @app_commands.autocomplete(evento=evento_autocomplete)
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)  # oculto para el resto; además se comprueba que seas el dueño
    async def split(self, interaction: discord.Interaction, evento: int):
        ev = await self.db.get_event(evento)
        if not ev or ev["guild_id"] != interaction.guild_id:
            await interaction.response.send_message("No encuentro ese evento. Elígelo de la lista.", ephemeral=True)
            return
        if interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("Los repartos solo los hace el dueño del servidor.", ephemeral=True)
            return
        if ev["status"] != "closed":
            await interaction.response.send_message(
                "Ese evento todavía no ha empezado (o está cancelado): se reparte cuando termina.", ephemeral=True)
            return
        if await self.db.split_of(ev["id"]):
            await interaction.response.send_message("Ese evento ya se repartió.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        # el anuncio saldrá aquí; la última vez que se haga /split manda
        here = interaction.channel if isinstance(interaction.channel, discord.Thread) else None
        await self.db.conn.execute("UPDATE events SET split_thread = ? WHERE id = ?", (here and here.id, ev["id"]))
        await self.db.conn.commit()
        web = self.events.web
        base = await web.public_url()
        if not base:
            await interaction.followup.send("La web no está disponible ahora mismo. Prueba en un minuto.",
                                            ephemeral=True)
            return
        url = f"{base}/login?t={web.sign(interaction.user.id, 15 * 60)}&go=split-{ev['id']}"
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label=f"Repartir «{ev['title']}»"[:80], url=url, emoji="💰"))
        msg = await interaction.followup.send(
            "Enlace **personal** a la página del reparto (bolsas, items, descuentos, costes extra y jugadores). "
            f"El anuncio saldrá {'en este hilo' if here else 'en el canal de la actividad: para que salga en un hilo, haz /split dentro de él'}. "
            "Este mensaje se borra en 60 s.", view=view, ephemeral=True, wait=True)
        try:
            await msg.delete(delay=60)
        except discord.HTTPException:
            pass


async def setup(bot):
    await bot.add_cog(Split(bot))

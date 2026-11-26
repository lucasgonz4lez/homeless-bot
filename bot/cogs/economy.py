"""Economía propia (sustituye a UnbelievaBoat): saldo por persona, clasificación y ajustes del staff.

- #balance (BALANCE_CHANNEL_ID) es un panel fijo: un mensaje con el bote del gremio y la clasificación, y botones
  privados (mi saldo, clasificación completa, mis movimientos, web). Se actualiza al momento cuando cambia un saldo
  (y cada 3 min por si acaso); se repone solo si se borra. El canal es de solo lectura.
- /bal [usuario] y /top → cualquiera, en cualquier canal, con respuesta privada. !bal y !lb ya no se usan: el bot
  contesta dónde está el panel.
- /dinero … → solo el dueño del servidor.
- Cada cambio queda en money_log (quién, cuánto, por qué, saldo resultante).
- El /split ingresa aquí con Economy.add().
- Quien sale del servidor (o es expulsado) pierde el saldo: pasa al bote del gremio (el saldo del bot). Además se
  repasa cada hora, por si le llega dinero después de irse (un split pendiente) o el bot estaba apagado.
"""
import asyncio
import logging
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot import config

log = logging.getLogger("bot.economy")
COIN = "🪙"
GOLD = 0xF1C40F

SCHEMA = """
CREATE TABLE IF NOT EXISTS balances (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    amount   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS money_log (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    delta    INTEGER NOT NULL,
    balance  INTEGER NOT NULL,      -- saldo después del cambio
    reason   TEXT    NOT NULL,
    by_id    INTEGER,               -- quién lo hizo (NULL = el bot)
    at       REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_money_log_user ON money_log (guild_id, user_id);
CREATE TABLE IF NOT EXISTS balance_panel (
    guild_id   INTEGER PRIMARY KEY,
    channel_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL
);
"""


def fmt(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def is_staff(member: discord.Member) -> bool:
    return member.guild_permissions.manage_guild or bool(
        config.EVENTS_ROLE_ID and member.get_role(config.EVENTS_ROLE_ID))


class BalancePanel(discord.ui.View):
    """Botones fijos del panel de #balance; todas las respuestas son privadas."""

    def __init__(self, cog: "Economy"):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Mi saldo", emoji="💰", style=discord.ButtonStyle.success, custom_id="bal:me")
    async def me(self, interaction: discord.Interaction, button):
        await interaction.response.send_message(
            embed=await self.cog.balance_embed(interaction.user, interaction.guild_id), ephemeral=True)

    @discord.ui.button(label="Clasificación", emoji="🏆", style=discord.ButtonStyle.primary, custom_id="bal:top")
    async def top(self, interaction: discord.Interaction, button):
        await interaction.response.send_message(
            embed=await self.cog.top_embed(interaction.guild, limit=25, me=interaction.user), ephemeral=True)

    @discord.ui.button(label="Mis movimientos", emoji="📜", style=discord.ButtonStyle.secondary, custom_id="bal:log")
    async def history(self, interaction: discord.Interaction, button):
        await interaction.response.send_message(
            embed=await self.cog.history_embed(interaction.user, interaction.guild_id), ephemeral=True)

    @discord.ui.button(label="Ver en la web", emoji="🌐", style=discord.ButtonStyle.secondary, custom_id="bal:web")
    async def web(self, interaction: discord.Interaction, button):
        events = interaction.client.get_cog("Events")
        if not events:
            await interaction.response.send_message("La web no está disponible ahora mismo.", ephemeral=True)
            return
        await events.send_link(interaction, go="money")


class Economy(commands.Cog):
    # solo el dueño del servidor; oculto al resto (además se comprueba al usarlo)
    dinero = app_commands.Group(name="dinero", description="Ajustar saldos (solo el dueño)", guild_only=True,
                                default_permissions=discord.Permissions(administrator=True))

    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db

    async def cog_load(self):
        await self.db.conn.executescript(SCHEMA)
        await self.db.conn.commit()
        self._seize_lock = asyncio.Lock()
        self._panel_lock = asyncio.Lock()
        self._panel_last: dict | None = None
        self._panel_task: asyncio.Task | None = None
        self._panel_dirty = False
        self.panel_view = BalancePanel(self)
        self.bot.add_view(self.panel_view)
        self.sweep_left.start()
        if config.BALANCE_CHANNEL_ID:
            self.panel_loop.start()

    async def cog_unload(self):
        self.sweep_left.cancel()
        self.panel_loop.cancel()

    # ------------------------------------------------ quien se va del servidor deja su saldo en el bote

    async def seize(self, guild: discord.Guild, user_id: int, name: str) -> int:
        """Pasa el saldo (si es positivo) de alguien que ya no está al bote del gremio. Devuelve cuánto."""
        if user_id == self.bot.user.id:
            return 0
        async with self._seize_lock:
            amount = await self.balance(guild.id, user_id)
            if amount <= 0:
                return 0
            await self.add(guild.id, user_id, -amount, "Salió del servidor: su saldo pasa al gremio", None, commit=False)
            await self.add(guild.id, self.bot.user.id, amount, f"Saldo de {name} (salió del servidor)"[:200], None,
                           commit=False)
            await self.db.conn.commit()
        log.info("%s (%s) salió del servidor: %s pasan al bote del gremio", name, user_id, amount)
        tickets = self.bot.get_cog("Tickets")
        if tickets:
            e = discord.Embed(title="🏦 Saldo al bote del gremio", color=GOLD,
                              description=f"**{discord.utils.escape_markdown(name)}** (<@{user_id}>) ya no está en el "
                                          f"servidor: sus **{fmt(amount)}** {COIN} pasan al bote del gremio.")
            try:
                await tickets.log_event(guild, e)
            except discord.HTTPException:
                pass
        return amount

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if not member.bot:
            await self.seize(member.guild, member.id, member.display_name)

    @tasks.loop(hours=1)
    async def sweep_left(self):
        for guild in self.bot.guilds:
            for row in await self.db._all("SELECT user_id FROM balances WHERE guild_id = ? AND amount > 0", (guild.id,)):
                uid = row["user_id"]
                if uid == self.bot.user.id or guild.get_member(uid):
                    continue
                try:  # confirmarlo con Discord: la lista en memoria puede estar incompleta
                    await guild.fetch_member(uid)
                    continue
                except discord.NotFound:
                    pass
                except discord.HTTPException:
                    continue
                last = await self.db._one("SELECT name FROM event_signups WHERE user_id = ? ORDER BY signed_at DESC LIMIT 1",
                                          (uid,))
                await self.seize(guild, uid, last["name"] if last else str(uid))

    @sweep_left.before_loop
    async def before_sweep(self):
        await self.bot.wait_until_ready()

    # ------------------------------------------------ API para otros cogs (/split)

    async def balance(self, guild_id: int, user_id: int) -> int:
        row = await self.db._one("SELECT amount FROM balances WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
        return row["amount"] if row else 0

    async def add(self, guild_id: int, user_id: int, delta: int, reason: str, by_id: int | None = None,
                  commit: bool = True) -> int:
        """Suma delta (puede ser negativo) y lo apunta en el historial. Devuelve el saldo nuevo."""
        row = await self.db._one(
            "INSERT INTO balances (guild_id, user_id, amount) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET amount = amount + excluded.amount RETURNING amount",
            (guild_id, user_id, delta))
        await self.db.conn.execute(
            "INSERT INTO money_log (guild_id, user_id, delta, balance, reason, by_id, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (guild_id, user_id, delta, row["amount"], reason[:200], by_id, time.time()))
        if commit:
            await self.db.conn.commit()
        self.panel_soon()
        return row["amount"]

    def panel_soon(self, delay: float = 2) -> None:
        """Actualiza el panel de #balance en cuanto cambia un saldo. Espera un poco para juntar los cambios seguidos
        (un reparto mueve muchos saldos a la vez) y para que quien llamó con commit=False ya haya confirmado."""
        if not config.BALANCE_CHANNEL_ID:
            return
        self._panel_dirty = True
        if self._panel_task and not self._panel_task.done():
            return  # ya hay una actualización en marcha: repetirá al acabar

        async def run():
            while self._panel_dirty:
                self._panel_dirty = False
                await asyncio.sleep(delay)
                try:
                    await self.sync_panel()
                except Exception:
                    log.exception("Fallo actualizando el panel de #balance")
        self._panel_task = asyncio.create_task(run())

    async def top(self, guild_id: int, limit: int = 10) -> list[dict]:
        # el bot guarda el bote del gremio (descuentos de los splits): no compite en el ranking
        return await self.db._all("SELECT user_id, amount FROM balances WHERE guild_id = ? AND amount != 0 AND user_id != ? "
                                  "ORDER BY amount DESC LIMIT ?", (guild_id, self.bot.user.id, limit))

    async def rank(self, guild_id: int, user_id: int) -> int | None:
        amount = await self.balance(guild_id, user_id)
        if not amount:
            return None
        if user_id == self.bot.user.id:
            return None
        row = await self.db._one("SELECT COUNT(*) + 1 AS r FROM balances WHERE guild_id = ? AND amount > ? AND user_id != ?",
                                 (guild_id, amount, self.bot.user.id))
        return row["r"]

    # ------------------------------------------------ vistas

    async def balance_embed(self, member: discord.abc.User, guild_id: int) -> discord.Embed:
        amount = await self.balance(guild_id, member.id)
        rank = await self.rank(guild_id, member.id)
        e = discord.Embed(color=GOLD, description=f"{COIN} **{fmt(amount)}**")
        e.set_author(name=getattr(member, "display_name", member.name), icon_url=member.display_avatar.url)
        if rank:
            e.set_footer(text=f"Puesto #{rank} en la clasificación")
        return e

    async def top_embed(self, guild: discord.Guild, limit: int = 10,
                        me: discord.abc.User | None = None) -> discord.Embed:
        rows = await self.top(guild.id, limit)
        lines = []
        for i, r in enumerate(rows, 1):
            m = guild.get_member(r["user_id"])
            name = discord.utils.escape_markdown(m.display_name) if m else f"<@{r['user_id']}>"
            mark = " ← tú" if me and r["user_id"] == me.id else ""
            lines.append(f"**{i}.** {name} · {COIN} {fmt(r['amount'])}{mark}")
        e = discord.Embed(title=f"🏆 Clasificación · {guild.name}", color=GOLD,
                          description="\n".join(lines) or "Todavía nadie tiene saldo.")
        if me and not any(r["user_id"] == me.id for r in rows):
            rank = await self.rank(guild.id, me.id)
            amount = await self.balance(guild.id, me.id)
            e.set_footer(text=f"Tú: puesto #{rank} · {fmt(amount)}" if rank else "Tú: sin saldo")
        return e

    async def history_embed(self, member: discord.abc.User, guild_id: int, limit: int = 10) -> discord.Embed:
        rows = await self.db._all("SELECT * FROM money_log WHERE guild_id = ? AND user_id = ? ORDER BY id DESC LIMIT ?",
                                  (guild_id, member.id, limit))
        lines = [f"<t:{int(r['at'])}:d> **{'+' if r['delta'] >= 0 else '−'}{fmt(abs(r['delta']))}** → "
                 f"{fmt(r['balance'])} · {discord.utils.escape_markdown(r['reason'][:80])}" for r in rows]
        e = discord.Embed(title="📜 Tus últimos movimientos", color=GOLD,
                          description="\n".join(lines) or "Todavía no tienes movimientos.")
        e.set_footer(text="Todos los movimientos: botón «Ver en la web» → Movimientos")
        return e

    async def panel_embed(self, guild: discord.Guild) -> discord.Embed:
        bank = await self.balance(guild.id, self.bot.user.id)
        row = await self.db._one("SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS total FROM balances "
                                 "WHERE guild_id = ? AND amount > 0 AND user_id != ?", (guild.id, self.bot.user.id))
        rows = await self.top(guild.id, 5)
        medals = ["🥇", "🥈", "🥉", "4.", "5."]
        top = []
        for i, r in enumerate(rows):
            m = guild.get_member(r["user_id"])
            name = discord.utils.escape_markdown(m.display_name) if m else f"<@{r['user_id']}>"
            top.append(f"{medals[i]} {name} · {COIN} {fmt(r['amount'])}")
        e = discord.Embed(title="⚖️ Balance de Los Vagabundos", color=GOLD, description=(
            "Aquí está el dinero de cada uno dentro del gremio: lo que cobras en los repartos de las actividades "
            "(splits) y los reequips. Para cobrarlo en el juego, habla con el staff.\n\n"
            "Pulsa los botones de abajo: **las respuestas solo las ves tú**."))
        e.add_field(name="🏛️ Bote del gremio", value=f"{COIN} **{fmt(bank)}**", inline=True)
        e.add_field(name="👥 En saldos de miembros", value=f"{COIN} **{fmt(row['total'])}** · {row['n']} personas",
                    inline=True)
        e.add_field(name="🏆 Top 5", value="\n".join(top) or "Todavía nadie tiene saldo.", inline=False)
        e.add_field(name="ℹ️ Cómo funciona", inline=False, value=(
            "• **Splits**: al repartir una actividad, tu parte se suma aquí a las 24 h.\n"
            "• **Donar**: en el anuncio del reparto puedes donar tu parte al bote del gremio.\n"
            "• **Reequips**: si mueres en una actividad, el gremio te lo puede reponer desde el bote.\n"
            "• Si te vas del servidor, tu saldo pasa al bote."))
        e.set_footer(text="Se actualiza al momento con cada movimiento")
        return e

    # ------------------------------------------------ panel fijo de #balance

    @tasks.loop(minutes=3)
    async def panel_loop(self):
        try:
            await self.sync_panel()
        except Exception:
            log.exception("Fallo actualizando el panel de #balance")

    @panel_loop.before_loop
    async def before_panel(self):
        await self.bot.wait_until_ready()

    async def sync_panel(self, force: bool = False) -> None:
        channel = self.bot.get_channel(config.BALANCE_CHANNEL_ID)
        if not isinstance(channel, discord.TextChannel):
            return
        async with self._panel_lock:
            guild = channel.guild
            embed = await self.panel_embed(guild)
            key = embed.to_dict()
            row = await self.db._one("SELECT * FROM balance_panel WHERE guild_id = ?", (guild.id,))
            if row and row["channel_id"] == channel.id:
                if key == self._panel_last and not force:
                    return
                try:
                    await channel.get_partial_message(row["message_id"]).edit(embed=embed, view=self.panel_view)
                    self._panel_last = key
                    return
                except discord.NotFound:
                    pass  # lo borraron: se publica otro
            msg = await channel.send(embed=embed, view=self.panel_view)
            try:
                await msg.pin(reason="Panel de balance")
            except discord.HTTPException:
                pass
            await self.db.conn.execute("INSERT OR REPLACE INTO balance_panel VALUES (?, ?, ?)",
                                       (guild.id, channel.id, msg.id))
            await self.db.conn.commit()
            self._panel_last = key
            log.info("Panel de #balance publicado (%s)", msg.id)

    # ------------------------------------------------ comandos para todos

    @app_commands.command(name="bal", description="Muestra tu saldo (o el de otra persona)")
    @app_commands.describe(usuario="De quién (por defecto, tú)")
    @app_commands.guild_only()
    async def bal(self, interaction: discord.Interaction, usuario: discord.Member | None = None):
        await interaction.response.send_message(
            embed=await self.balance_embed(usuario or interaction.user, interaction.guild_id), ephemeral=True)

    @app_commands.command(name="top", description="Clasificación de saldos del servidor")
    @app_commands.guild_only()
    async def top_cmd(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            embed=await self.top_embed(interaction.guild, limit=25, me=interaction.user), ephemeral=True)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """!bal, !lb… ya no se usan: se indica el panel de #balance y se borra todo a los pocos segundos."""
        if message.author.bot or not message.guild:
            return
        parts = message.content.strip().split()
        if not parts or parts[0].lower() not in ("!bal", "!balance", "!lb", "!leaderboard", "!top"):
            return
        where = f"<#{config.BALANCE_CHANNEL_ID}>" if config.BALANCE_CHANNEL_ID else "#balance"
        try:
            await message.reply(f"Ahora el saldo y la clasificación están en el panel de {where} (botones), "
                                 "o usa `/bal` y `/top`.", mention_author=False, delete_after=10)
            await message.delete(delay=10)
        except discord.HTTPException:
            pass

    # ------------------------------------------------ staff

    async def _staff_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != interaction.guild.owner_id:
            await interaction.response.send_message("Los saldos solo los toca el dueño del servidor.", ephemeral=True)
            return False
        return True

    async def _adjust(self, interaction: discord.Interaction, usuario: discord.Member, delta: int, motivo: str | None,
                      verb: str):
        new = await self.add(interaction.guild_id, usuario.id, delta, motivo or verb, interaction.user.id)
        log.info("%s: %s %+d a %s (saldo %d)", verb, interaction.user, delta, usuario, new)
        await interaction.response.send_message(
            f"✅ {verb}: {COIN} **{fmt(abs(delta))}** {'a' if delta >= 0 else 'de'} {usuario.mention}. "
            f"Saldo: {COIN} **{fmt(new)}**" + (f"\n> {motivo}" if motivo else ""),
            allowed_mentions=discord.AllowedMentions.none(), ephemeral=True)

    @dinero.command(name="añadir", description="Suma dinero a alguien")
    @app_commands.describe(cantidad="Cantidad (1500000, 1.5m, 300k…)", motivo="Opcional")
    async def add_cmd(self, interaction: discord.Interaction, usuario: discord.Member, cantidad: str,
                      motivo: str | None = None):
        if not await self._staff_check(interaction):
            return
        from bot.cogs.split import parse_amount
        n = parse_amount(cantidad)
        if not n:
            await interaction.response.send_message("Cantidad no válida. Ej.: `1500000`, `1.5m`, `300k`.",
                                                    ephemeral=True)
            return
        await self._adjust(interaction, usuario, n, motivo, "Añadido")

    @dinero.command(name="dar", description="Pasa dinero de tu saldo (o del bote del gremio) a otra persona")
    @app_commands.describe(usuario="A quién se lo das", cantidad="Cantidad (1500000, 1.5m, 300k…) o «todo»",
                           desde="De dónde sale (por defecto, tu saldo)", motivo="Opcional")
    @app_commands.choices(desde=[app_commands.Choice(name="Mi saldo", value="yo"),
                                 app_commands.Choice(name="Bote del gremio", value="bote")])
    async def give_cmd(self, interaction: discord.Interaction, usuario: discord.Member, cantidad: str,
                       desde: app_commands.Choice[str] | None = None, motivo: str | None = None):
        if not await self._staff_check(interaction):
            return
        from bot.cogs.split import parse_amount
        bank = bool(desde and desde.value == "bote")
        src = self.bot.user.id if bank else interaction.user.id
        src_name = "el bote del gremio" if bank else "tu saldo"
        if src == usuario.id:
            await interaction.response.send_message("El origen y el destino son la misma cuenta.", ephemeral=True)
            return
        have = await self.balance(interaction.guild_id, src)
        n = have if cantidad.strip().lower() in ("todo", "all") else parse_amount(cantidad)
        if not n or n <= 0:
            await interaction.response.send_message("Cantidad no válida. Ej.: `1500000`, `1.5m`, `300k` o `todo`.",
                                                    ephemeral=True)
            return
        if n > have:
            await interaction.response.send_message(
                f"En {src_name} solo hay {COIN} **{fmt(have)}**.", ephemeral=True)
            return
        giver = "Bote del gremio" if bank else interaction.user.display_name
        left = await self.add(interaction.guild_id, src, -n, f"Dado a {usuario.display_name}"
                              + (f" · {motivo}" if motivo else ""), interaction.user.id, commit=False)
        new = await self.add(interaction.guild_id, usuario.id, n, f"Recibido de {giver}"
                             + (f" · {motivo}" if motivo else ""), interaction.user.id)
        log.info("Dar: %s pasa %d de %s a %s (saldo %d)", interaction.user, n, src, usuario, new)
        dm = await self.notify_received(usuario, n, new, "el bote del gremio" if bank else interaction.user.display_name,
                                        motivo)
        await interaction.response.send_message(
            f"✅ {COIN} **{fmt(n)}** de {src_name} a {usuario.mention}. Saldo de {usuario.mention}: "
            f"{COIN} **{fmt(new)}** · queda en {src_name}: {COIN} **{fmt(left)}**" + (f"\n> {motivo}" if motivo else "")
            + ("\n📩 Le he avisado por mensaje privado." if dm else "\n⚠️ No le pude avisar por privado (los tiene cerrados)."),
            allowed_mentions=discord.AllowedMentions.none(), ephemeral=True)

    async def notify_received(self, member: discord.Member, amount: int, new: int, giver: str,
                              motivo: str | None) -> bool:
        """MD a quien recibe dinero con /dinero dar. Devuelve si llegó."""
        e = discord.Embed(title="💰 Has recibido dinero", color=GOLD, description=(
            f"**{discord.utils.escape_markdown(giver)}** te ha dado {COIN} **{fmt(amount)}** en "
            f"**{discord.utils.escape_markdown(member.guild.name)}**."))
        if motivo:
            e.add_field(name="Motivo", value=motivo[:1024], inline=False)
        e.add_field(name="Tu saldo ahora", value=f"{COIN} **{fmt(new)}**", inline=False)
        if config.BALANCE_CHANNEL_ID:
            e.set_footer(text="Míralo cuando quieras en el canal #balance")
        e.timestamp = discord.utils.utcnow()
        try:
            await member.send(embed=e)
            return True
        except discord.HTTPException:
            return False

    @dinero.command(name="quitar", description="Resta dinero a alguien (p. ej. al pagarle en el juego)")
    @app_commands.describe(cantidad="Cantidad o «todo»", motivo="Opcional")
    async def remove_cmd(self, interaction: discord.Interaction, usuario: discord.Member, cantidad: str,
                         motivo: str | None = None):
        if not await self._staff_check(interaction):
            return
        from bot.cogs.split import parse_amount
        n = await self.balance(interaction.guild_id, usuario.id) if cantidad.strip().lower() in ("todo", "all") \
            else parse_amount(cantidad)
        if not n:
            await interaction.response.send_message("Cantidad no válida (o el saldo ya es 0).", ephemeral=True)
            return
        await self._adjust(interaction, usuario, -n, motivo, "Quitado")

    @dinero.command(name="reclamar", description="Pone el saldo de alguien a 0 (le has pagado todo) y dice cuánto era")
    @app_commands.describe(motivo="Opcional")
    async def claim_cmd(self, interaction: discord.Interaction, usuario: discord.Member, motivo: str | None = None):
        if not await self._staff_check(interaction):
            return
        n = await self.balance(interaction.guild_id, usuario.id)
        if not n:
            await interaction.response.send_message(f"{usuario.mention} ya tiene el saldo a 0.", ephemeral=True,
                                                    allowed_mentions=discord.AllowedMentions.none())
            return
        await self._adjust(interaction, usuario, -n, motivo, "Reclamado")

    @dinero.command(name="fijar", description="Pone el saldo de alguien en una cantidad exacta")
    @app_commands.describe(cantidad="Saldo final", motivo="Opcional")
    async def set_cmd(self, interaction: discord.Interaction, usuario: discord.Member, cantidad: str,
                      motivo: str | None = None):
        if not await self._staff_check(interaction):
            return
        from bot.cogs.split import parse_amount
        n = 0 if cantidad.strip() == "0" else parse_amount(cantidad)
        if n is None:
            await interaction.response.send_message("Cantidad no válida.", ephemeral=True)
            return
        delta = n - await self.balance(interaction.guild_id, usuario.id)
        await self._adjust(interaction, usuario, delta, motivo, "Saldo fijado")

    @dinero.command(name="historial", description="Últimos movimientos de alguien")
    async def history_cmd(self, interaction: discord.Interaction, usuario: discord.Member):
        if not await self._staff_check(interaction):
            return
        rows = await self.db._all("SELECT * FROM money_log WHERE guild_id = ? AND user_id = ? ORDER BY id DESC LIMIT 15",
                                  (interaction.guild_id, usuario.id))
        lines = [f"<t:{int(r['at'])}:d> {'+' if r['delta'] >= 0 else '−'}{fmt(abs(r['delta']))} → {fmt(r['balance'])}"
                 f" · {r['reason']}" for r in rows]
        e = discord.Embed(title=f"Movimientos de {usuario.display_name}", color=GOLD,
                          description="\n".join(lines)[:4000] or "Sin movimientos.")
        await interaction.response.send_message(embed=e, ephemeral=True)


    @dinero.command(name="banco", description="Banco: todo el dinero, separado en el tuyo, el de la comunidad y lo que debes")
    async def bank_cmd(self, interaction: discord.Interaction):
        if not await self._staff_check(interaction):
            return
        guild = interaction.guild
        rows = await self.db._all("SELECT user_id, amount FROM balances WHERE guild_id = ? AND amount != 0 "
                                  "ORDER BY amount DESC", (guild.id,))
        mine = sum(r["amount"] for r in rows if r["user_id"] == guild.owner_id)
        community = sum(r["amount"] for r in rows if r["user_id"] == self.bot.user.id)
        people = [r for r in rows if r["user_id"] not in (guild.owner_id, self.bot.user.id)]
        owed = sum(r["amount"] for r in people)
        e = discord.Embed(title="🏦 Banco", color=GOLD,
                          description=f"Total en saldos: {COIN} **{fmt(mine + community + owed)}**")
        e.add_field(name="👑 Tuyo", value=f"{COIN} **{fmt(mine)}**", inline=True)
        e.add_field(name="🏛️ Comunidad", value=f"{COIN} **{fmt(community)}**\n-# descuentos de los splits", inline=True)
        e.add_field(name="🤝 Debes a la gente", value=f"{COIN} **{fmt(owed)}**\n-# {len(people)} personas", inline=True)
        if people:
            lines = [f"<@{r['user_id']}> {COIN} {fmt(r['amount'])}" for r in people[:25]]
            if len(people) > 25:
                lines.append(f"… y {len(people) - 25} más")
            e.add_field(name="A quién", value="\n".join(lines)[:1024], inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)

async def setup(bot):
    await bot.add_cog(Economy(bot))

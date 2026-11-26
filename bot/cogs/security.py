"""Seguridad del servidor: anti-raid, anti-spam, anti-nuke y avisos. Todo se apunta en 🛡️・seguridad.

- Anti-raid: si entran RAID_JOINS personas en RAID_WINDOW segundos, se activa el «modo raid»: la verificación del
  servidor sube a Alta y se expulsa a las cuentas con menos de NEW_ACCOUNT_DAYS días que entren mientras dure. Se
  quita solo tras RAID_COOLDOWN sin entradas en avalancha (y se devuelve la verificación que había).
- Cuentas nuevas: cada entrada de una cuenta con menos de NEW_ACCOUNT_DAYS días se avisa (sin hacer nada).
- Anti-spam (no aplica a quien puede gestionar mensajes): muchos mensajes seguidos, el mismo mensaje repetido
  (también en varios canales) o un mensaje con muchas menciones → se borran, aislamiento temporal (timeout) y aviso.
  Invitaciones a otros servidores de gente sin rol (MIEMBRO, contenido o cooldown) → se borran.
- Anti-nuke: si alguien (que no sea el dueño ni este bot) borra varios canales o roles, o banea/expulsa a varios
  en poco tiempo, se le quitan todos los roles y se avisa al dueño. Además se avisa de cada borrado de canal o rol,
  de bots añadidos y de roles a los que se da Administrador.
- /seguridad estado|raid (solo dueño o administradores).
"""
import asyncio
import logging
import re
import time
from collections import defaultdict, deque
from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot import config

log = logging.getLogger("bot.security")
SCHEMA = """
CREATE TABLE IF NOT EXISTS security_state (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""
RED, ORANGE, YELLOW, GREEN, GREY = 0xED4245, 0xE67E22, 0xF1C40F, 0x57F287, 0x99AAB5

RAID_JOINS = 8             # entradas…
RAID_WINDOW = 60           # …en estos segundos = raid
RAID_COOLDOWN = 15 * 60    # el modo raid se quita tras este tiempo sin avalancha
NEW_ACCOUNT_DAYS = 7

FLOOD_MSGS, FLOOD_WINDOW = 6, 5        # 6 mensajes en 5 s
DUP_MSGS, DUP_WINDOW = 4, 30           # el mismo texto 4 veces en 30 s
MASS_MENTIONS = 6                      # menciones a personas o roles en un mensaje
TIMEOUT_FIRST, TIMEOUT_REPEAT = timedelta(minutes=10), timedelta(hours=1)
REPEAT_WINDOW = 3600

NUKE_WINDOW = 60
NUKE_LIMITS = {"channel": 3, "role": 3, "ban": 4, "kick": 5}   # acciones de un mismo autor en NUKE_WINDOW
INVITE = re.compile(r"(discord\.gg|discord(app)?\.com/invite)/[\w-]+", re.I)


def trusted(member: discord.abc.User) -> bool:
    p = getattr(member, "guild_permissions", None)  # un User (sin servidor) no tiene permisos: no es de confianza
    if p is None:
        return False
    return member.bot or member.id == member.guild.owner_id or p.administrator or p.manage_messages


class Security(commands.Cog):
    grupo = app_commands.Group(name="seguridad", description="Seguridad del servidor (dueño y administradores)",
                               guild_only=True, default_permissions=discord.Permissions(administrator=True))

    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self.joins: deque[float] = deque()
        self.raid_until = 0.0
        self.raid_kicked = 0
        self.msgs: dict[int, deque] = defaultdict(deque)          # user → (ts, mensaje)
        self.offenses: dict[int, float] = {}                      # user → última sanción
        self.actions: dict[tuple[int, str], deque] = defaultdict(deque)  # (autor, tipo) → timestamps
        self.neutralized: dict[int, float] = {}
        self._punishing: set[int] = set()

    async def cog_load(self):
        await self.db.conn.executescript(SCHEMA)
        await self.db.conn.commit()
        row = await self.db._one("SELECT value FROM security_state WHERE key = 'raid_until'")
        self.raid_until = float(row["value"]) if row and row["value"] else 0.0
        self.raid_check.start()

    async def cog_unload(self):
        self.raid_check.cancel()

    # ------------------------------------------------ utilidades

    @property
    def guild(self) -> discord.Guild | None:
        return self.bot.get_guild(config.GUILD_ID) if config.GUILD_ID else (self.bot.guilds or [None])[0]

    async def state(self, key: str, value: str | None = None) -> str | None:
        if value is None:
            row = await self.db._one("SELECT value FROM security_state WHERE key = ?", (key,))
            return row["value"] if row else None
        await self.db.conn.execute("INSERT OR REPLACE INTO security_state VALUES (?, ?)", (key, value))
        await self.db.conn.commit()
        return value

    async def alert(self, title: str, description: str, color: int = ORANGE, ping_owner: bool = False,
                    fields: list[tuple[str, str]] | None = None) -> None:
        guild = self.guild
        channel = self.bot.get_channel(config.SECURITY_CHANNEL_ID) if config.SECURITY_CHANNEL_ID else None
        log.warning("%s: %s", title, description.replace("\n", " "))
        if not guild or not isinstance(channel, discord.TextChannel):
            return
        e = discord.Embed(title=title, description=description[:4000], color=color,
                          timestamp=discord.utils.utcnow())
        for name, value in fields or []:
            e.add_field(name=name, value=value[:1024] or "—", inline=False)
        try:
            await channel.send(content=f"<@{guild.owner_id}>" if ping_owner else None, embed=e,
                               allowed_mentions=discord.AllowedMentions(users=True) if ping_owner
                               else discord.AllowedMentions.none())
        except discord.HTTPException as ex:
            log.warning("No pude avisar en el canal de seguridad: %s", ex)

    # ------------------------------------------------ anti-raid

    @property
    def raid(self) -> bool:
        return time.time() < self.raid_until

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot or (self.guild and member.guild.id != self.guild.id):
            return
        now = time.time()
        self.joins.append(now)
        while self.joins and self.joins[0] < now - RAID_WINDOW:
            self.joins.popleft()
        age_days = (discord.utils.utcnow() - member.created_at).total_seconds() / 86400
        if len(self.joins) >= RAID_JOINS:
            await self.start_raid(member.guild, f"{len(self.joins)} entradas en {RAID_WINDOW} s")
        if self.raid and age_days < NEW_ACCOUNT_DAYS:
            try:
                try:
                    await member.send(f"El servidor **{member.guild.name}** está protegido ahora mismo frente a "
                                      "entradas masivas y no admite cuentas recién creadas. Prueba más tarde.")
                except discord.HTTPException:
                    pass
                await member.kick(reason=f"Modo raid: cuenta de {age_days:.1f} días")
                self.raid_kicked += 1
                log.info("Modo raid: expulsado %s (cuenta de %.1f días)", member, age_days)
            except discord.HTTPException as e:
                log.warning("Modo raid: no pude expulsar a %s: %s", member, e)
            return
        if age_days < NEW_ACCOUNT_DAYS:
            await self.alert("🆕 Cuenta nueva", f"{member.mention} (`{member}`) ha entrado con una cuenta de "
                             f"**{age_days:.1f} días** (creada <t:{int(member.created_at.timestamp())}:R>).",
                             color=YELLOW)

    async def start_raid(self, guild: discord.Guild, why: str, manual_by: discord.Member | None = None) -> None:
        was = self.raid
        self.raid_until = time.time() + RAID_COOLDOWN
        await self.state("raid_until", str(self.raid_until))
        if was:
            return
        self.raid_kicked = 0
        prev = await self.state("raid_prev_verification")
        if prev is None or not prev:
            await self.state("raid_prev_verification", str(guild.verification_level.value))
        try:
            if guild.verification_level < discord.VerificationLevel.high:
                await guild.edit(verification_level=discord.VerificationLevel.high, reason=f"Modo raid: {why}")
        except discord.HTTPException as e:
            log.warning("No pude subir la verificación: %s", e)
        await self.alert("🚨 Modo raid activado", (
            f"Motivo: **{why}**" + (f" (por {manual_by.mention})" if manual_by else "") + ".\n\n"
            "• Verificación del servidor subida a **Alta** (hace falta 10 min en Discord para escribir).\n"
            f"• Se expulsa a las cuentas de menos de {NEW_ACCOUNT_DAYS} días que entren.\n"
            f"• Se quita solo tras {RAID_COOLDOWN // 60} min sin avalancha, o con `/seguridad raid desactivar`."),
            color=RED, ping_owner=True)

    async def stop_raid(self, guild: discord.Guild, by: discord.Member | None = None) -> None:
        self.raid_until = 0.0
        await self.state("raid_until", "0")
        prev = await self.state("raid_prev_verification")
        await self.state("raid_prev_verification", "")
        if prev:
            try:
                await guild.edit(verification_level=discord.VerificationLevel(int(prev)), reason="Fin del modo raid")
            except discord.HTTPException as e:
                log.warning("No pude devolver la verificación: %s", e)
        await self.alert("✅ Modo raid desactivado", (f"Por {by.mention}. " if by else "Sin avalancha de entradas. ")
                         + f"Expulsadas durante el modo raid: **{self.raid_kicked}**. Verificación devuelta a como estaba.",
                         color=GREEN)

    @tasks.loop(minutes=1)
    async def raid_check(self):
        if self.raid_until and not self.raid and self.guild:
            await self.stop_raid(self.guild)

    @raid_check.before_loop
    async def before(self):
        await self.bot.wait_until_ready()

    # ------------------------------------------------ anti-spam

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        author = message.author
        if not message.guild or message.webhook_id or trusted(author):
            return
        if self.guild and message.guild.id != self.guild.id:
            return
        now = time.time()
        q = self.msgs[author.id]
        q.append((now, message))
        while q and q[0][0] < now - max(FLOOD_WINDOW, DUP_WINDOW):
            q.popleft()
        reason = None
        if sum(1 for t, _ in q if t >= now - FLOOD_WINDOW) >= FLOOD_MSGS:
            reason = f"{FLOOD_MSGS} o más mensajes en {FLOOD_WINDOW} s"
        text = message.content.strip().lower()
        if not reason and text and len(text) > 3 and sum(1 for _, m in q if m.content.strip().lower() == text) >= DUP_MSGS:
            reason = f"el mismo mensaje {DUP_MSGS} veces en {DUP_WINDOW} s"
        mentions = len(set(message.raw_mentions)) + len(set(message.raw_role_mentions))
        if not reason and mentions >= MASS_MENTIONS:
            reason = f"{mentions} menciones en un mensaje"
        if reason:
            await self.punish(author, reason, [m for _, m in q])
            return
        if INVITE.search(message.content) and not any(author.get_role(r) for r in config.ACTIVITY_ROLE_IDS):
            try:
                await message.delete()
            except discord.HTTPException:
                pass
            await self.alert("🔗 Invitación borrada", f"{author.mention} en {message.channel.mention}:\n"
                             f"> {discord.utils.escape_markdown(message.content[:300])}", color=YELLOW)

    async def punish(self, member: discord.Member, reason: str, messages: list[discord.Message]) -> None:
        if member.id in self._punishing:
            return
        self._punishing.add(member.id)
        try:
            self.msgs.pop(member.id, None)
            for m in messages:  # se borran los mensajes de la ráfaga
                try:
                    await m.delete()
                except discord.HTTPException:
                    pass
            repeat = time.time() - self.offenses.get(member.id, 0) < REPEAT_WINDOW
            self.offenses[member.id] = time.time()
            length = TIMEOUT_REPEAT if repeat else TIMEOUT_FIRST
            done = True
            try:
                await member.timeout(length, reason=f"Anti-spam: {reason}")
            except discord.HTTPException as e:
                done = False
                log.warning("No pude aislar a %s: %s", member, e)
            sample = next((m.content for m in reversed(messages) if m.content), "")
            await self.alert("🧹 Spam frenado", (
                f"{member.mention} (`{member}`): **{reason}**.\n"
                f"Borrados {len(messages)} mensajes · "
                + (f"aislado **{int(length.total_seconds() // 60)} min**" if done else "⚠️ no pude aislarlo")
                + (" (reincidente)" if repeat else "")
                + (f"\n> {discord.utils.escape_markdown(sample[:300])}" if sample else "")),
                color=ORANGE)
        finally:
            self._punishing.discard(member.id)

    # ------------------------------------------------ anti-nuke y auditoría

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry):
        guild = entry.guild
        if self.guild and guild.id != self.guild.id:
            return
        actor = entry.user or (guild.get_member(entry.user_id) if entry.user_id else None)
        actor_id = entry.user_id or (actor.id if actor else 0)
        if not actor_id or actor_id == self.bot.user.id:
            return
        A = discord.AuditLogAction
        kind = {A.channel_delete: "channel", A.role_delete: "role", A.ban: "ban", A.kick: "kick",
                A.member_prune: "kick"}.get(entry.action)
        who = f"<@{actor_id}>"
        if entry.action == A.channel_delete:
            name = getattr(entry.before, "name", None) or getattr(entry.target, "id", "?")
            await self.alert("🗑️ Canal borrado", f"{who} ha borrado el canal **{name}**.", color=GREY)
        elif entry.action == A.role_delete:
            name = getattr(entry.before, "name", None) or getattr(entry.target, "id", "?")
            await self.alert("🗑️ Rol borrado", f"{who} ha borrado el rol **{name}**.", color=GREY)
        elif entry.action == A.bot_add:
            await self.alert("🤖 Bot añadido", f"{who} ha añadido el bot <@{getattr(entry.target, 'id', 0)}>.",
                             color=ORANGE, ping_owner=actor_id != guild.owner_id)
        elif entry.action in (A.role_update, A.role_create):
            after = getattr(entry.after, "permissions", None)
            before = getattr(entry.before, "permissions", None)
            if after and after.administrator and not (before and before.administrator):
                role = getattr(entry.target, "id", "?")
                await self.alert("⚠️ Rol con Administrador", f"{who} ha dado **Administrador** al rol <@&{role}>.",
                                 color=RED, ping_owner=actor_id != guild.owner_id)
        elif entry.action == A.member_role_update:
            added = getattr(entry.after, "roles", None) or []
            admin = [r for r in added if isinstance(r, discord.Role) and r.permissions.administrator]
            if admin and actor_id != guild.owner_id:
                target = getattr(entry.target, "id", 0)
                await self.alert("⚠️ Rol de administrador dado", f"{who} ha dado {' '.join(r.mention for r in admin)} "
                                 f"a <@{target}>.", color=RED, ping_owner=True)
        if not kind or actor_id == guild.owner_id:
            return
        now = time.time()
        q = self.actions[(actor_id, kind)]
        q.append(now)
        while q and q[0] < now - NUKE_WINDOW:
            q.popleft()
        if len(q) >= NUKE_LIMITS[kind]:
            await self.neutralize(guild, actor_id, f"{len(q)} acciones «{kind}» en {NUKE_WINDOW} s")

    async def neutralize(self, guild: discord.Guild, user_id: int, why: str) -> None:
        if time.time() - self.neutralized.get(user_id, 0) < 300:
            return
        self.neutralized[user_id] = time.time()
        member = guild.get_member(user_id)
        removed, kept = [], []
        if member:
            me = guild.me
            for r in member.roles:
                if r.is_default() or r.managed:
                    continue
                (removed if r < me.top_role else kept).append(r)
            if removed:
                try:
                    await member.remove_roles(*removed, reason=f"Anti-nuke: {why}")
                except discord.HTTPException as e:
                    kept += removed
                    removed = []
                    log.warning("Anti-nuke: no pude quitar roles a %s: %s", member, e)
        await self.alert("🛑 Posible ataque frenado", (
            f"<@{user_id}>: **{why}**.\n"
            + (f"Roles quitados: {' '.join(r.mention for r in removed)}\n" if removed else "")
            + (f"⚠️ No pude quitar: {' '.join(r.mention for r in kept)} (están por encima del bot o son de una "
               "integración: quítaselos tú, o expúlsalo si es un bot)\n" if kept else "")
            + "Revisa el registro de auditoría y devuélvele los roles si era legítimo."),
            color=RED, ping_owner=True)

    # ------------------------------------------------ comandos

    async def _check(self, interaction: discord.Interaction) -> bool:
        m = interaction.user
        if isinstance(m, discord.Member) and (m.id == m.guild.owner_id or m.guild_permissions.administrator):
            return True
        await interaction.response.send_message("Solo el dueño y los administradores.", ephemeral=True)
        return False

    @grupo.command(name="estado", description="Cómo está la protección del servidor")
    async def estado(self, interaction: discord.Interaction):
        if not await self._check(interaction):
            return
        g = interaction.guild
        raid = (f"🚨 **Activo** hasta <t:{int(self.raid_until)}:t> · expulsadas {self.raid_kicked}" if self.raid
                else "✅ Inactivo")
        e = discord.Embed(title="🛡️ Seguridad", color=RED if self.raid else GREEN)
        e.add_field(name="Modo raid", value=raid, inline=False)
        e.add_field(name="Anti-raid", value=f"{RAID_JOINS} entradas en {RAID_WINDOW} s → modo raid", inline=False)
        e.add_field(name="Anti-spam", value=(f"{FLOOD_MSGS} mensajes en {FLOOD_WINDOW} s · mismo mensaje {DUP_MSGS} "
                                             f"veces · {MASS_MENTIONS}+ menciones → borrar y aislar "
                                             f"{int(TIMEOUT_FIRST.total_seconds() // 60)} min (1 h si repite)"),
                    inline=False)
        e.add_field(name="Anti-nuke", value=", ".join(f"{n} {k}" for k, n in NUKE_LIMITS.items())
                    + f" en {NUKE_WINDOW} s → quitar roles", inline=False)
        e.add_field(name="Servidor", value=(f"Verificación: **{g.verification_level.name}** · "
                                            f"2FA para moderar: **{'sí' if g.mfa_level.value else 'no'}** · "
                                            f"Filtro de contenido: **{g.explicit_content_filter.name}**"),
                    inline=False)
        await interaction.response.send_message(embed=e, ephemeral=True)

    @grupo.command(name="raid", description="Activa o desactiva a mano el modo raid")
    @app_commands.choices(accion=[app_commands.Choice(name="activar", value="on"),
                                  app_commands.Choice(name="desactivar", value="off")])
    async def raid_cmd(self, interaction: discord.Interaction, accion: app_commands.Choice[str]):
        if not await self._check(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        if accion.value == "on":
            await self.start_raid(interaction.guild, "activado a mano", manual_by=interaction.user)
            await interaction.followup.send("🚨 Modo raid activado.", ephemeral=True)
        else:
            if not self.raid_until:
                await interaction.followup.send("El modo raid no estaba activo.", ephemeral=True)
                return
            await self.stop_raid(interaction.guild, by=interaction.user)
            await interaction.followup.send("✅ Modo raid desactivado.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Security(bot))

"""Sistema de tickets: panel con botón, canales privados, cierre y transcripciones."""
import asyncio
import io
import logging
import re
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from bot.cogs.links import LinkButton
from bot.net import NET_ERRORS, retry

log = logging.getLogger("bot.tickets")

TICKET_PERMS = discord.PermissionOverwrite(
    view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True
)
BOT_PERMS = discord.PermissionOverwrite(
    view_channel=True, send_messages=True, read_message_history=True, attach_files=True, embed_links=True,
    manage_messages=True,
)
CLOSE_DELAY = 5  # segundos entre el aviso de cierre y el borrado del canal


def slug(text: str, max_len: int = 20) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:max_len].strip("-") or "ticket"


def is_staff(member: discord.Member, cfg: dict | None) -> bool:
    if member.guild_permissions.manage_guild:
        return True
    return bool(cfg and cfg["staff_role_id"] and member.get_role(cfg["staff_role_id"]))


# ---------------------------------------------------------------- componentes

class OpenTicketButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ticket:open:(?P<type_id>\d+)"):
    """Botón del panel. Persistente: sobrevive a reinicios porque el tipo va en el custom_id."""

    def __init__(self, type_id: int, label: str = "Abrir ticket", emoji: str | None = None):
        super().__init__(discord.ui.Button(
            label=label, emoji=emoji, style=discord.ButtonStyle.primary, custom_id=f"ticket:open:{type_id}",
        ))
        self.type_id = type_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["type_id"]))

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("Tickets").start_open(interaction, self.type_id)


# Datos que se le piden a la persona dentro del canal del ticket.
REQUIRED_INFO = (
    "🔗 Pulsa **Vincular personaje** y escribe tu nick de Albion (obligatorio)",
    "⚔️ Tu **fama, IP y rol** (tank, healer, dps…)",
    "🤝 **Cómo nos conociste**",
    "📸 Capturas de tu personaje si las necesitas",
)


class TicketControls(discord.ui.View):
    """Botones dentro del canal del ticket. custom_id fijos → persistentes."""

    def __init__(self, cog: "Tickets"):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Aceptar como miembro", emoji="✅", style=discord.ButtonStyle.success,
                       custom_id="ticket:accept:member")
    async def accept_member(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.accept(interaction, "member")

    @discord.ui.button(label="Aceptar como contenido", emoji="🎥", style=discord.ButtonStyle.primary,
                       custom_id="ticket:accept:content")
    async def accept_content(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog.accept(interaction, "content")

    @discord.ui.button(label="Cerrar", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="ticket:close")
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self.cog.check_can_close(interaction):
            return
        await interaction.response.send_message(
            "¿Seguro que quieres cerrar este ticket?", view=ConfirmClose(self.cog), ephemeral=True
        )


class ConfirmClose(discord.ui.View):
    def __init__(self, cog: "Tickets"):
        super().__init__(timeout=60)
        self.cog = cog

    @discord.ui.button(label="Sí, cerrar", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Cerrando ticket…", view=None)
        await self.cog.close_ticket(interaction, reason=None)

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Cierre cancelado.", view=None)


# ---------------------------------------------------------------- cog

class Tickets(commands.Cog):
    admin = app_commands.Group(
        name="tickets", description="Configuración del sistema de tickets",
        guild_only=True, default_permissions=discord.Permissions(manage_guild=True),
    )
    ticket = app_commands.Group(name="ticket", description="Acciones dentro de un ticket", guild_only=True)

    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self._opening: set[int] = set()  # usuarios con un ticket creándose ahora mismo

    async def cog_load(self):
        self.bot.add_dynamic_items(OpenTicketButton)
        self.bot.add_view(TicketControls(self))

    async def cog_unload(self):
        self.bot.remove_dynamic_items(OpenTicketButton)

    # ------------------------------------------------ helpers

    async def log_event(self, guild: discord.Guild, embed: discord.Embed, file: discord.File | None = None):
        cfg = await self.db.get_config(guild.id)
        channel = cfg and cfg["log_channel_id"] and guild.get_channel(cfg["log_channel_id"])
        if not channel:
            return
        try:
            if file:  # un File solo se puede enviar una vez: sin reintento
                await channel.send(embed=embed, file=file)
            else:
                await retry(lambda: channel.send(embed=embed), "escribir en el canal de logs")
        except (discord.HTTPException, *NET_ERRORS):
            log.warning("No pude escribir en el canal de logs de %s", guild.id)

    async def current_ticket(self, interaction: discord.Interaction) -> dict | None:
        """Devuelve el ticket abierto del canal actual o responde con un error."""
        ticket = await self.db.ticket_by_channel(interaction.channel_id)
        if not ticket or ticket["status"] != "open":
            await self._reply(interaction, "Esto solo funciona dentro de un ticket abierto.")
            return None
        return ticket

    @staticmethod
    async def _reply(interaction: discord.Interaction, msg: str, ephemeral: bool = True):
        """Responde al usuario; si la interacción ya expiró (red lenta) no rompe el flujo."""
        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=ephemeral)
            else:
                await interaction.response.send_message(msg, ephemeral=ephemeral)
        except (discord.HTTPException, *NET_ERRORS) as e:
            log.warning("No pude responder a %s (%s): %s", interaction.user, type(e).__name__, msg)

    async def require_staff(self, interaction: discord.Interaction) -> bool:
        cfg = await self.db.get_config(interaction.guild_id)
        if is_staff(interaction.user, cfg):
            return True
        await self._reply(interaction, "Solo el staff puede hacer esto.")
        return False

    # ------------------------------------------------ abrir

    async def start_open(self, interaction: discord.Interaction, type_id: int):
        # Responder a Discord lo primero: hay solo 3 s y la red del portátil es lenta.
        # Si aun así llega tarde, seguimos y creamos el ticket igual (el usuario lo verá en la lista de canales).
        try:
            await interaction.response.defer(ephemeral=True, thinking=True)
        except (discord.NotFound, discord.HTTPException):
            log.warning("La respuesta al botón llegó tarde (%s); creo el ticket igualmente", interaction.user)

        user_id = interaction.user.id
        if user_id in self._opening:  # doble clic mientras se crea
            return await self._reply(interaction, "Tu ticket se está creando, espera un momento…")
        self._opening.add(user_id)
        try:
            cfg = await self.db.get_config(interaction.guild_id)
            if not cfg or not interaction.guild.get_channel(cfg["category_id"] or 0):
                return await self._reply(interaction, "El sistema de tickets no está configurado. Avisa a un admin.")
            existing = await self.db.open_ticket_of(interaction.guild_id, user_id)
            if existing:
                channel = interaction.guild.get_channel(existing["channel_id"])
                if channel:
                    return await self._reply(interaction, f"Ya tienes un ticket abierto: {channel.mention}")
                await self.db.close_ticket(existing["channel_id"], None)  # su canal ya no existe
            await self.create_ticket(interaction, type_id)
        finally:
            self._opening.discard(user_id)

    async def create_ticket(self, interaction: discord.Interaction, type_id: int):
        guild, user = interaction.guild, interaction.user
        cfg = await self.db.get_config(guild.id)
        category = guild.get_channel(cfg["category_id"])
        staff_role = guild.get_role(cfg["staff_role_id"]) if cfg["staff_role_id"] else None
        ttype = await self.db.get_type(guild.id, type_id) if type_id else None

        number = await self.db.next_number(guild.id)
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            user: TICKET_PERMS,
            guild.me: BOT_PERMS,
        }
        if staff_role:
            overwrites[staff_role] = TICKET_PERMS
        prefix = slug(ttype["name"], 12) if ttype else "ticket"
        channel = await guild.create_text_channel(
            f"{prefix}-{number:04d}-{slug(user.name, 20)}",
            category=category,
            overwrites=overwrites,
            topic=f"Ticket #{number} de {user} ({user.id})",
            reason=f"Ticket #{number} abierto por {user}",
        )
        await self.db.create_ticket(guild.id, number, channel.id, user.id, type_id or None, None)

        embed = discord.Embed(
            title=f"🎫 Ticket #{number}" + (f" · {ttype['name']}" if ttype else ""),
            description="Gracias por postularte. Escribe aquí abajo:\n\n"
                        + "\n".join(f"> {item}" for item in REQUIRED_INFO)
                        + "\n\nUn reclutador revisará tu postulación lo antes posible.",
            color=discord.Color.blurple(),
            timestamp=datetime.now(timezone.utc),
        )
        embed.set_footer(text=f"Abierto por {user}", icon_url=user.display_avatar.url)
        pings = user.mention + (f" {staff_role.mention}" if staff_role else "")
        view = TicketControls(self)
        view.add_item(LinkButton())
        await retry(lambda: channel.send(
            content=pings, embed=embed, view=view,
            allowed_mentions=discord.AllowedMentions(users=True, roles=True),
        ), "enviar el mensaje del ticket")
        await self._reply(interaction, f"✅ Tu ticket fue creado: {channel.mention}")

        await self.log_event(guild, discord.Embed(
            title="📥 Ticket abierto",
            description=f"**#{number}** {channel.mention} por {user.mention}"
                        + (f"\nTipo: {ttype['name']}" if ttype else ""),
            color=discord.Color.green(),
            timestamp=datetime.now(timezone.utc),
        ))

    # ------------------------------------------------ cerrar

    async def check_can_close(self, interaction: discord.Interaction) -> bool:
        ticket = await self.current_ticket(interaction)
        if not ticket:
            return False
        return await self.require_staff(interaction)  # solo moderadores cierran

    # ------------------------------------------------ aceptar

    async def accept(self, interaction: discord.Interaction, kind: str):
        """Da el rol (miembro o contenido) al dueño del ticket y lo cierra."""
        ticket = await self.current_ticket(interaction)
        if not ticket or not await self.require_staff(interaction):
            return
        guild = interaction.guild
        cfg = await self.db.get_config(guild.id)
        key, other_key = ("member_role_id", "content_role_id") if kind == "member" else ("content_role_id", "member_role_id")
        role = guild.get_role(cfg[key] or 0)
        if not role:
            return await self._reply(interaction, "No hay rol configurado para esto. Usa `/tickets roles`.")
        member = guild.get_member(ticket["owner_id"])
        if member is None:
            try:
                member = await guild.fetch_member(ticket["owner_id"])
            except discord.NotFound:
                return await self._reply(interaction, "Esa persona ya no está en el servidor. Cierra el ticket.")
        links = self.bot.get_cog("Links")
        if links and not await links.get_link(member.id):
            return await self._reply(
                interaction, f"{member.mention} aún no ha vinculado su personaje de Albion. Tiene que pulsar "
                             "«🔗 Vincular personaje» en este ticket (o usa `/vinculo poner`).")

        await interaction.response.defer()
        reason = f"Aceptado por {interaction.user} (ticket #{ticket['number']})"
        await member.add_roles(role, reason=reason)
        other = guild.get_role(cfg[other_key] or 0)
        if other and other in member.roles:  # miembro y contenido son excluyentes
            await member.remove_roles(other, reason=reason)
        await retry(lambda: interaction.channel.send(embed=discord.Embed(
            description=f"✅ {member.mention} ha sido aceptado como **{role.name}** por {interaction.user.mention}.",
            color=discord.Color.green(),
        )), "anunciar la aceptación")
        await self.close_ticket(interaction, reason=f"Aceptado como {role.name}")

    async def close_ticket(self, interaction: discord.Interaction, reason: str | None):
        channel = interaction.channel
        ticket = await self.db.ticket_by_channel(channel.id)
        if not ticket or not await self.db.close_ticket(channel.id, interaction.user.id):
            return await self._reply(interaction, "Este ticket ya se está cerrando.")

        await channel.send(embed=discord.Embed(
            description=f"🔒 Ticket cerrado por {interaction.user.mention}"
                        + (f"\nMotivo: {reason}" if reason else "")
                        + f"\nEl canal se borra en {CLOSE_DELAY} segundos.",
            color=discord.Color.red(),
        ))

        transcript = await self.build_transcript(channel, ticket)
        filename = f"transcripcion-{ticket['number']:04d}.txt"
        guild = interaction.guild
        owner = guild.get_member(ticket["owner_id"]) or await self._fetch_user(ticket["owner_id"])

        embed = discord.Embed(
            title="📤 Ticket cerrado",
            description=f"**#{ticket['number']}** `{channel.name}`\n"
                        f"Abierto por <@{ticket['owner_id']}> · Cerrado por {interaction.user.mention}"
                        + (f"\nMotivo de cierre: {reason}" if reason else ""),
            color=discord.Color.red(),
            timestamp=datetime.now(timezone.utc),
        )
        await self.log_event(guild, embed, discord.File(io.BytesIO(transcript), filename))

        if owner:
            try:
                await owner.send(
                    f"Tu ticket **#{ticket['number']}** en **{guild.name}** fue cerrado"
                    + (f" ({reason})" if reason else "") + ". Te dejo la transcripción.",
                    file=discord.File(io.BytesIO(transcript), filename),
                )
            except discord.HTTPException:
                pass  # tiene los DMs cerrados

        await asyncio.sleep(CLOSE_DELAY)
        try:
            await channel.delete(reason=f"Ticket #{ticket['number']} cerrado por {interaction.user}")
        except discord.NotFound:
            pass

    async def _fetch_user(self, user_id: int) -> discord.User | None:
        try:
            return await self.bot.fetch_user(user_id)
        except discord.HTTPException:
            return None

    @staticmethod
    async def build_transcript(channel: discord.TextChannel, ticket: dict) -> bytes:
        opened = datetime.fromtimestamp(ticket["opened_at"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        lines = [
            f"Transcripción del ticket #{ticket['number']} — #{channel.name}",
            f"Servidor: {channel.guild.name}",
            f"Abierto: {opened} por usuario {ticket['owner_id']}",
            "=" * 60,
        ]
        async for m in channel.history(limit=None, oldest_first=True):
            parts = [m.content] if m.content else []
            for e in m.embeds:
                text = " | ".join(x for x in (e.title, e.description) if x)
                if text:
                    parts.append(f"[embed] {text}")
            parts += [f"[adjunto] {a.url}" for a in m.attachments]
            ts = m.created_at.strftime("%Y-%m-%d %H:%M")
            lines.append(f"[{ts}] {m.author} ({m.author.id}): {' '.join(parts)}")
        return "\n".join(lines).encode()

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel):
        # Si alguien borra un canal de ticket a mano, lo damos por cerrado.
        await self.db.close_ticket(channel.id, None)

    # ------------------------------------------------ /tickets (admins)

    @admin.command(name="config", description="Configura la categoría, el rol de staff y el canal de logs")
    @app_commands.describe(
        categoria="Categoría donde se crean los canales de ticket",
        rol_staff="Rol que ve y atiende todos los tickets",
        canal_logs="Canal donde se registran aperturas, cierres y transcripciones",
    )
    async def config(self, interaction: discord.Interaction, categoria: discord.CategoryChannel,
                     rol_staff: discord.Role, canal_logs: discord.TextChannel | None = None):
        me = interaction.guild.me
        perms = categoria.permissions_for(me)
        missing = [name for name, ok in (
            ("Gestionar canales", perms.manage_channels),
            ("Gestionar roles", perms.manage_roles),
            ("Ver canales", perms.view_channel),
        ) if not ok]
        await self.db.set_config(interaction.guild_id, categoria.id, rol_staff.id, canal_logs and canal_logs.id)
        msg = (f"✅ Configurado.\nCategoría: **{categoria.name}** · Staff: {rol_staff.mention}"
               f" · Logs: {canal_logs.mention if canal_logs else '—'}\n"
               "Ahora agrega tipos con `/tickets tipo-agregar` (opcional) y publica el panel con `/tickets panel`.")
        if missing:
            msg += f"\n⚠️ Me faltan permisos en esa categoría: {', '.join(missing)}."
        await interaction.response.send_message(msg, ephemeral=True)

    @admin.command(name="roles", description="Roles que dan los botones «Aceptar como miembro / contenido»")
    @app_commands.describe(miembro="Rol al aceptar como miembro", contenido="Rol al aceptar como contenido")
    async def accept_roles(self, interaction: discord.Interaction, miembro: discord.Role,
                           contenido: discord.Role | None = None):
        if not await self.db.get_config(interaction.guild_id):
            return await interaction.response.send_message("Primero usa `/tickets config`.", ephemeral=True)
        await self.db.set_accept_roles(interaction.guild_id, miembro.id, contenido and contenido.id)
        await interaction.response.send_message(
            f"✅ Aceptar como miembro → {miembro.mention}"
            + (f" · Aceptar como contenido → {contenido.mention}" if contenido else ""),
            ephemeral=True,
        )

    @admin.command(name="tipo-agregar", description="Agrega un tipo de ticket (un botón más en el panel)")
    @app_commands.describe(nombre="Ej: Soporte, Reportes, Compras", emoji="Ej: 🛠️", descripcion="Se muestra en el panel")
    async def type_add(self, interaction: discord.Interaction, nombre: app_commands.Range[str, 1, 40],
                       emoji: str | None = None, descripcion: app_commands.Range[str, 1, 200] | None = None):
        if len(await self.db.list_types(interaction.guild_id)) >= 25:
            return await interaction.response.send_message("Máximo 25 tipos.", ephemeral=True)
        if emoji:
            emoji = emoji.strip()
            pe = discord.PartialEmoji.from_str(emoji)
            if not pe.id and (len(emoji) > 8 or emoji.isascii()):
                return await interaction.response.send_message("Ese emoji no es válido.", ephemeral=True)
        type_id = await self.db.add_type(interaction.guild_id, nombre, emoji, descripcion)
        await interaction.response.send_message(
            f"✅ Tipo **{nombre}** agregado (id {type_id}). Vuelve a publicar el panel para que aparezca.", ephemeral=True
        )

    @admin.command(name="tipo-quitar", description="Quita un tipo de ticket")
    @app_commands.describe(id="ID del tipo (lo ves con /tickets tipos)")
    async def type_remove(self, interaction: discord.Interaction, id: int):
        ok = await self.db.remove_type(interaction.guild_id, id)
        await interaction.response.send_message(
            "✅ Tipo quitado. Vuelve a publicar el panel." if ok else "No existe un tipo con ese id.", ephemeral=True
        )

    @admin.command(name="tipos", description="Lista los tipos de ticket")
    async def type_list(self, interaction: discord.Interaction):
        types = await self.db.list_types(interaction.guild_id)
        if not types:
            msg = "No hay tipos: el panel muestra un único botón “Abrir ticket”."
        else:
            msg = "\n".join(f"`{t['id']}` {t['emoji'] or ''} **{t['name']}** — {t['description'] or ''}" for t in types)
        await interaction.response.send_message(msg, ephemeral=True)

    @admin.command(name="panel", description="Publica el panel para abrir tickets en este canal")
    @app_commands.describe(titulo="Título del panel", descripcion="Texto del panel")
    async def panel(self, interaction: discord.Interaction,
                    titulo: app_commands.Range[str, 1, 256] = "🎫 Soporte",
                    descripcion: app_commands.Range[str, 1, 2000] = "¿Necesitas ayuda? Pulsa un botón para abrir un ticket privado con el staff."):
        if not await self.db.get_config(interaction.guild_id):
            return await interaction.response.send_message("Primero usa `/tickets config`.", ephemeral=True)
        types = await self.db.list_types(interaction.guild_id)
        embed = discord.Embed(title=titulo, description=descripcion.replace("\\n", "\n"), color=discord.Color.blurple())
        view = discord.ui.View(timeout=None)
        if types:
            for t in types:
                if t["description"]:
                    embed.add_field(name=f"{t['emoji'] or ''} {t['name']}".strip(), value=t["description"], inline=False)
                view.add_item(OpenTicketButton(t["id"], label=t["name"], emoji=t["emoji"]))
        else:
            view.add_item(OpenTicketButton(0, emoji="📩"))
        try:
            await interaction.channel.send(embed=embed, view=view)
        except discord.HTTPException as e:
            return await interaction.response.send_message(
                f"No pude publicar el panel (¿algún emoji inválido o me faltan permisos acá?): {e.text}", ephemeral=True
            )
        await interaction.response.send_message("✅ Panel publicado.", ephemeral=True)

    # ------------------------------------------------ /ticket (dentro de un ticket)

    @ticket.command(name="cerrar", description="Cierra este ticket")
    @app_commands.describe(motivo="Motivo del cierre (opcional)")
    async def close_cmd(self, interaction: discord.Interaction, motivo: str | None = None):
        if not await self.check_can_close(interaction):
            return
        await interaction.response.send_message("Cerrando ticket…", ephemeral=True)
        await self.close_ticket(interaction, reason=motivo)

    @ticket.command(name="agregar", description="Agrega a alguien a este ticket")
    async def add_cmd(self, interaction: discord.Interaction, usuario: discord.Member):
        if not await self.current_ticket(interaction) or not await self.require_staff(interaction):
            return
        await interaction.channel.set_permissions(usuario, overwrite=TICKET_PERMS, reason=f"Agregado por {interaction.user}")
        await interaction.response.send_message(f"➕ {usuario.mention} fue agregado al ticket.")

    @ticket.command(name="quitar", description="Quita a alguien de este ticket")
    async def remove_cmd(self, interaction: discord.Interaction, usuario: discord.Member):
        ticket = await self.current_ticket(interaction)
        if not ticket or not await self.require_staff(interaction):
            return
        if usuario.id == ticket["owner_id"]:
            return await self._reply(interaction, "No puedes quitar al dueño del ticket. Ciérralo si hace falta.")
        await interaction.channel.set_permissions(usuario, overwrite=None, reason=f"Quitado por {interaction.user}")
        await interaction.response.send_message(f"➖ {usuario.mention} fue quitado del ticket.")

    @ticket.command(name="renombrar", description="Cambia el nombre del canal del ticket")
    async def rename_cmd(self, interaction: discord.Interaction, nombre: app_commands.Range[str, 1, 90]):
        if not await self.current_ticket(interaction) or not await self.require_staff(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        # Discord limita los renombres de canal a 2 cada 10 minutos.
        await interaction.channel.edit(name=nombre, reason=f"Renombrado por {interaction.user}")
        await interaction.followup.send(f"✏️ Canal renombrado a `{interaction.channel.name}`.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Tickets(bot))

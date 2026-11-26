"""Vincular la cuenta de Discord con el personaje de Albion.

- Botón persistente «link:open» (en cada ticket y en el canal 🔗・vincular): pide el nick, lo busca en la
  API de Albion, enseña el personaje y, al confirmar, guarda el vínculo y pone el nick como apodo.
- Un personaje solo puede estar vinculado a una cuenta de Discord.
- Los tickets no se pueden aceptar hasta que la persona se vincula (lo comprueba tickets.py con get_link).
- Quien está vinculado lleva el rol LINKED_ROLE_ID (sin permisos, solo para verlo). Se pone/quita al vincular o
  desvincular, al volver a entrar al servidor y, al arrancar, se sincroniza con la tabla.
"""
import asyncio
import logging
import time
from datetime import datetime, timezone

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from bot import config
from bot.net import NET_ERRORS

log = logging.getLogger("bot.links")
SCHEMA = """
CREATE TABLE IF NOT EXISTS albion_links (
    user_id      INTEGER PRIMARY KEY,
    player_id    TEXT NOT NULL UNIQUE,
    name         TEXT NOT NULL,
    albion_guild TEXT NOT NULL DEFAULT '',
    linked_at    INTEGER NOT NULL,
    linked_by    INTEGER NOT NULL
);
"""


def fmt(n) -> str:
    return f"{int(n or 0):,}".replace(",", ".")


def player_embed(p: dict, title: str) -> discord.Embed:
    guild = p.get("GuildName") or "sin gremio"
    alliance = p.get("AllianceName")
    e = discord.Embed(title=title, color=discord.Color.blurple(),
                      url=f"https://albiononline.com/killboard/player/{p['Id']}")
    e.add_field(name="Personaje", value=discord.utils.escape_markdown(p["Name"]), inline=True)
    e.add_field(name="Gremio", value=discord.utils.escape_markdown(guild + (f" ({alliance})" if alliance else "")),
                inline=True)
    e.add_field(name="​", value="​", inline=True)
    e.add_field(name="Fama de kills", value=fmt(p.get("KillFame")), inline=True)
    e.add_field(name="Fama de muertes", value=fmt(p.get("DeathFame")), inline=True)
    pve = ((p.get("LifetimeStatistics") or {}).get("PvE") or {}).get("Total")
    e.add_field(name="Fama PvE", value=fmt(pve) if pve is not None else "—", inline=True)
    return e


# ---------------------------------------------------------------- componentes

class LinkButton(discord.ui.DynamicItem[discord.ui.Button], template=r"link:open"):
    def __init__(self):
        super().__init__(discord.ui.Button(label="Vincular personaje", emoji="🔗", style=discord.ButtonStyle.success,
                                           custom_id="link:open"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(LinkModal(interaction.client.get_cog("Links")))


class LinkModal(discord.ui.Modal, title="Vincular personaje de Albion"):
    nick = discord.ui.TextInput(label="Tu nick en Albion (servidor Europa)", min_length=2, max_length=20,
                                placeholder="Escríbelo exactamente como sale en el juego")

    def __init__(self, cog: "Links"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.cog.propose(interaction, interaction.user, self.nick.value.strip())


class ConfirmLink(discord.ui.View):
    def __init__(self, cog: "Links", member: discord.Member, player: dict, by: discord.Member):
        super().__init__(timeout=180)
        self.cog, self.member, self.player, self.by = cog, member, player, by

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.by.id

    @discord.ui.button(label="Sí, es este", emoji="✅", style=discord.ButtonStyle.success)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="Vinculando…", embed=None, view=None)
        msg = await self.cog.save(interaction, self.member, self.player, self.by)
        await interaction.edit_original_response(content=msg)

    @discord.ui.button(label="No", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            content="Cancelado. Vuelve a pulsar «Vincular personaje» y revisa cómo se escribe el nick.",
            embed=None, view=None)


# ---------------------------------------------------------------- cog

class Links(commands.Cog):
    staff = app_commands.Group(name="vinculo", description="Vínculos Discord ↔ Albion (staff)", guild_only=True,
                               default_permissions=discord.Permissions(manage_guild=True))

    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self.session: aiohttp.ClientSession | None = None

    async def cog_load(self):
        await self.db.conn.executescript(SCHEMA)
        await self.db.conn.commit()
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20),
                                             headers={"User-Agent": "los-vagabundos-discord-bot"})
        self.bot.add_dynamic_items(LinkButton)
        self._sync_task = asyncio.create_task(self.sync_roles())

    async def cog_unload(self):
        self._sync_task.cancel()
        self.bot.remove_dynamic_items(LinkButton)
        await self.session.close()

    # ------------------------------------------------ datos

    async def get_link(self, user_id: int) -> dict | None:
        return await self.db._one("SELECT * FROM albion_links WHERE user_id=?", (user_id,))

    async def links(self) -> list[dict]:
        return await self.db._all("SELECT * FROM albion_links ORDER BY name COLLATE NOCASE")

    async def find_player(self, nick: str) -> dict | None:
        """Busca el personaje con ese nombre exacto (sin distinguir mayúsculas). None si no existe."""
        async with self.session.get(f"{config.ALBION_API}/search", params={"q": nick}) as r:
            r.raise_for_status()
            data = await r.json(content_type=None)
        match = next((p for p in data.get("players") or [] if p["Name"].lower() == nick.lower()), None)
        if not match:
            return None
        try:  # detalle con la fama PvE; si falla, vale con lo de la búsqueda
            async with self.session.get(f"{config.ALBION_API}/players/{match['Id']}") as r:
                if r.status == 200:
                    match = {**match, **await r.json(content_type=None)}
        except (aiohttp.ClientError, *NET_ERRORS):
            pass
        return match

    # ------------------------------------------------ rol «Vinculado»

    def linked_role(self, guild: discord.Guild | None) -> discord.Role | None:
        return guild.get_role(config.LINKED_ROLE_ID) if guild and config.LINKED_ROLE_ID else None

    async def set_role(self, member: discord.Member, linked: bool):
        role = self.linked_role(member.guild)
        if not role or (role in member.roles) == linked:
            return
        try:
            if linked:
                await member.add_roles(role, reason="Cuenta vinculada con Albion")
            else:
                await member.remove_roles(role, reason="Ya no está vinculada con Albion")
        except discord.HTTPException as e:
            log.warning("No pude %s el rol Vinculado a %s: %s", "dar" if linked else "quitar", member, e)

    async def sync_roles(self):
        """Al arrancar: el rol lo llevan exactamente los que están en albion_links."""
        await self.bot.wait_until_ready()
        linked = {r["user_id"] for r in await self.links()}
        for guild in self.bot.guilds:
            role = self.linked_role(guild)
            if not role:
                continue
            added = removed = 0
            for m in guild.members:
                want = m.id in linked and not m.bot
                if want != (role in m.roles):
                    await self.set_role(m, want)
                    added += want
                    removed += not want
            if added or removed:
                log.info("Rol Vinculado: %d puestos, %d quitados", added, removed)

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if await self.get_link(member.id):
            await self.set_role(member, True)

    # ------------------------------------------------ flujo

    async def propose(self, interaction: discord.Interaction, member: discord.Member, nick: str):
        """Busca el nick y enseña el personaje con botones para confirmar."""
        try:
            player = await self.find_player(nick)
        except (aiohttp.ClientError, *NET_ERRORS) as e:
            log.warning("Búsqueda de %r falló: %s", nick, e)
            return await interaction.followup.send(
                "La web de Albion no responde ahora mismo. Prueba otra vez en un rato.", ephemeral=True)
        if not player:
            return await interaction.followup.send(
                f"No encuentro a **{discord.utils.escape_markdown(nick)}** en el servidor de Europa. Revisa que esté "
                "bien escrito. Si el personaje es muy nuevo, la web de Albion puede tardar un poco en tenerlo.",
                ephemeral=True)
        owner = await self.db._one("SELECT user_id FROM albion_links WHERE player_id=?", (player["Id"],))
        if owner and owner["user_id"] != member.id:
            return await interaction.followup.send(
                f"**{discord.utils.escape_markdown(player['Name'])}** ya está vinculado a otra cuenta de Discord. "
                "Si es tuyo, avisa al staff.", ephemeral=True)
        who = "tu personaje" if member.id == interaction.user.id else f"el personaje de {member.display_name}"
        await interaction.followup.send(
            content=f"¿Es este {who}?", embed=player_embed(player, "🔍 Personaje encontrado"),
            view=ConfirmLink(self, member, player, interaction.user), ephemeral=True)

    async def save(self, interaction: discord.Interaction, member: discord.Member, player: dict,
                   by: discord.abc.User) -> str:
        owner = await self.db._one("SELECT user_id FROM albion_links WHERE player_id=?", (player["Id"],))
        if owner and owner["user_id"] != member.id:
            return "Ese personaje se acaba de vincular a otra cuenta. Avisa al staff."
        previous = await self.get_link(member.id)
        await self.db.conn.execute(
            "INSERT INTO albion_links (user_id, player_id, name, albion_guild, linked_at, linked_by) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET player_id=excluded.player_id, "
            "name=excluded.name, albion_guild=excluded.albion_guild, linked_at=excluded.linked_at, "
            "linked_by=excluded.linked_by",
            (member.id, player["Id"], player["Name"], player.get("GuildName") or "", int(time.time()), by.id))
        await self.db.conn.commit()

        nick_note = ""
        if member.display_name != player["Name"]:
            try:
                await member.edit(nick=player["Name"], reason="Vinculado con su personaje de Albion")
            except discord.Forbidden:
                nick_note = "\n(No puedo cambiarte el apodo porque tu rol está por encima del mío.)"
            except discord.HTTPException as e:
                nick_note = f"\n(No pude cambiar el apodo: {e.text})"

        await self.set_role(member, True)
        await self.announce(interaction, member, player, previous, by)
        name = discord.utils.escape_markdown(player["Name"])
        if member.id == by.id:
            return f"✅ Listo, tu cuenta queda vinculada a **{name}**.{nick_note}"
        return f"✅ {member.mention} queda vinculado a **{name}**.{nick_note}"

    async def announce(self, interaction: discord.Interaction, member: discord.Member, player: dict,
                       previous: dict | None, by: discord.abc.User):
        """Si es su ticket, lo deja a la vista del staff; y siempre lo apunta en el canal de logs."""
        embed = player_embed(player, "🔗 Personaje vinculado")
        embed.description = f"{member.mention} ↔ **{discord.utils.escape_markdown(player['Name'])}**"
        if previous and previous["player_id"] != player["Id"]:
            embed.description += f"\nAntes: {discord.utils.escape_markdown(previous['name'])}"
        if by.id != member.id:
            embed.description += f"\nVinculado por {by.mention}"
        embed.timestamp = datetime.now(timezone.utc)

        ticket = await self.db.ticket_by_channel(interaction.channel_id or 0)
        if ticket and ticket["status"] == "open" and ticket["owner_id"] == member.id:
            try:
                await interaction.channel.send(embed=embed)
            except discord.HTTPException:
                pass
        tickets = self.bot.get_cog("Tickets")
        if tickets and interaction.guild:
            await tickets.log_event(interaction.guild, embed)

    # ------------------------------------------------ /vinculo (staff)

    @staff.command(name="ver", description="Muestra con qué personaje está vinculado alguien")
    async def show(self, interaction: discord.Interaction, usuario: discord.Member):
        link = await self.get_link(usuario.id)
        if not link:
            return await interaction.response.send_message(f"{usuario.mention} no está vinculado.", ephemeral=True)
        await interaction.response.send_message(
            f"{usuario.mention} ↔ **{discord.utils.escape_markdown(link['name'])}** "
            f"({discord.utils.escape_markdown(link['albion_guild'] or 'sin gremio')}) · desde <t:{link['linked_at']}:d>"
            f"\nhttps://albiononline.com/killboard/player/{link['player_id']}", ephemeral=True)

    @staff.command(name="poner", description="Vincula a alguien con un personaje (por si no puede hacerlo él)")
    @app_commands.describe(usuario="Persona de Discord", nick="Nick exacto en Albion")
    async def set_link(self, interaction: discord.Interaction, usuario: discord.Member,
                       nick: app_commands.Range[str, 2, 20]):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.propose(interaction, usuario, nick.strip())

    @staff.command(name="quitar", description="Quita el vínculo de alguien")
    async def remove(self, interaction: discord.Interaction, usuario: discord.Member):
        cur = await self.db.conn.execute("DELETE FROM albion_links WHERE user_id=?", (usuario.id,))
        await self.db.conn.commit()
        if cur.rowcount:
            await self.set_role(usuario, False)
        await interaction.response.send_message(
            f"🗑️ Vínculo de {usuario.mention} quitado." if cur.rowcount else f"{usuario.mention} no estaba vinculado.",
            ephemeral=True)

    @staff.command(name="faltan", description="Quién de MIEMBRO, contenido o cooldown no se ha vinculado")
    async def missing(self, interaction: discord.Interaction):
        linked = {r["user_id"] for r in await self.links()}
        role_ids = set(config.EVENT_MENTION_ROLE_IDS) | set(config.LINK_ROLE_IDS)
        people = sorted((m for m in interaction.guild.members if not m.bot and m.id not in linked
                         and any(r.id in role_ids for r in m.roles)), key=lambda m: m.display_name.lower())
        total = sum(1 for m in interaction.guild.members if not m.bot and any(r.id in role_ids for r in m.roles))
        if not people:
            return await interaction.response.send_message(f"✅ Los {total} están vinculados.", ephemeral=True)
        text = f"Faltan **{len(people)}** de {total}:\n" + ", ".join(m.mention for m in people)
        await interaction.response.send_message(text[:2000], ephemeral=True)


async def setup(bot):
    await bot.add_cog(Links(bot))

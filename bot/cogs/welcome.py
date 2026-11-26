"""Bienvenida: anuncia a los que entran y les indica dónde postularse."""
import logging
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from bot.net import NET_ERRORS, retry

log = logging.getLogger("bot.welcome")


class Welcome(commands.Cog):
    group = app_commands.Group(
        name="bienvenida", description="Mensaje de bienvenida a los nuevos",
        guild_only=True, default_permissions=discord.Permissions(manage_guild=True),
    )

    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db

    def build_embed(self, member: discord.Member, apply_channel: discord.abc.GuildChannel | None) -> discord.Embed:
        guild = member.guild
        desc = f"¡Bienvenido/a {member.mention} a **{guild.name}**!"
        if apply_channel:
            desc += f"\nPara unirte al gremio, postúlate en {apply_channel.mention}."
        embed = discord.Embed(description=desc, color=discord.Color.blurple(), timestamp=datetime.now(timezone.utc))
        embed.set_author(name=f"{member.display_name} se ha unido", icon_url=member.display_avatar.url)
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.set_footer(text=f"Miembro n.º {guild.member_count}")
        return embed

    async def welcome(self, member: discord.Member) -> None:
        cfg = await self.db.get_welcome(member.guild.id)
        if not cfg:
            return
        guild = member.guild
        channel = guild.get_channel(cfg["channel_id"] or 0)
        apply_channel = guild.get_channel(cfg["apply_channel_id"] or 0)
        if channel:
            try:
                await retry(lambda: channel.send(
                    content=member.mention, embed=self.build_embed(member, apply_channel),
                    allowed_mentions=discord.AllowedMentions(users=True),
                ), "enviar la bienvenida")
            except (discord.HTTPException, *NET_ERRORS):
                log.warning("No pude enviar la bienvenida en %s", channel.id)
        if cfg["dm"]:
            text = f"¡Hola, {member.display_name}! Bienvenido/a a **{guild.name}**."
            if apply_channel:
                text += (f"\nPara unirte al gremio entra en {apply_channel.mention} y pulsa **Postularme**. "
                         "Se abrirá un canal privado donde podrás escribir tus datos y un reclutador "
                         "revisará tu postulación.")
            try:
                await retry(lambda: member.send(text), "enviar el DM de bienvenida")
            except (discord.HTTPException, *NET_ERRORS):
                pass  # DMs cerrados o red caída

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if not member.bot:
            await self.welcome(member)

    @group.command(name="config", description="Configura dónde se da la bienvenida")
    @app_commands.describe(
        canal="Canal donde se anuncia a los que entran",
        canal_postulacion="Canal al que se indica ir para postularse",
        dm="Enviar también un mensaje privado al nuevo con las instrucciones",
    )
    async def config(self, interaction: discord.Interaction, canal: discord.TextChannel,
                     canal_postulacion: discord.TextChannel | None = None, dm: bool = True):
        await self.db.set_welcome(interaction.guild_id, canal.id, canal_postulacion and canal_postulacion.id, dm)
        await interaction.response.send_message(
            f"✅ Bienvenidas en {canal.mention}"
            + (f", enviando a los nuevos a {canal_postulacion.mention}" if canal_postulacion else "")
            + (" y con mensaje privado." if dm else "."),
            ephemeral=True,
        )

    @group.command(name="probar", description="Simula tu propia llegada para ver cómo queda la bienvenida")
    async def test(self, interaction: discord.Interaction):
        if not await self.db.get_welcome(interaction.guild_id):
            return await interaction.response.send_message("Primero usa `/bienvenida config`.", ephemeral=True)
        await interaction.response.send_message("Enviando bienvenida de prueba…", ephemeral=True)
        await self.welcome(interaction.user)


async def setup(bot):
    await bot.add_cog(Welcome(bot))

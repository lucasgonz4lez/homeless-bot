"""Borra automáticamente los comandos de otros bots (p. ej. m!play) para mantener limpios los canales."""
import asyncio
import logging

import discord
from discord import app_commands
from discord.ext import commands

log = logging.getLogger("bot.autodelete")


class AutoDelete(commands.Cog):
    group = app_commands.Group(
        name="autoborrar", description="Borrar automáticamente los comandos en un canal",
        guild_only=True, default_permissions=discord.Permissions(manage_messages=True),
    )

    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self.rules: dict[int, dict] = {}  # channel_id -> regla (caché de la BD)

    async def cog_load(self):
        self.rules = {r["channel_id"]: r for r in await self.db.all_autodelete()}

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        rule = self.rules.get(message.channel.id)
        if not rule or message.author.id == self.bot.user.id:
            return  # nuestros mensajes (las instrucciones) nunca se borran
        if message.author.bot:
            if not rule["bot_delay"]:
                return
            delay = rule["bot_delay"]  # respuestas de otros bots: tiempo para leerlas
        elif message.content.lower().startswith(rule["prefix"].lower()):
            delay = rule["delay"]  # comandos: esperar a que el otro bot los lea
        else:
            return
        await asyncio.sleep(delay)
        try:
            await message.delete()
        except discord.NotFound:
            pass
        except discord.HTTPException as e:
            log.warning("No pude borrar un comando en %s: %s", message.channel.id, e)

    @group.command(name="activar", description="Borra los mensajes que empiecen por un prefijo en este canal")
    @app_commands.describe(prefijo="Ej: m!", segundos="Espera antes de borrar (para que el otro bot lo lea)",
                           segundos_bots="Borrar también las respuestas de otros bots tras estos segundos (0 = no)",
                           canal="Canal (por defecto, este)")
    async def enable(self, interaction: discord.Interaction, prefijo: app_commands.Range[str, 1, 10],
                     segundos: app_commands.Range[int, 1, 60] = 3,
                     segundos_bots: app_commands.Range[int, 0, 3600] = 30,
                     canal: discord.TextChannel | None = None):
        canal = canal or interaction.channel
        await self.db.set_autodelete(interaction.guild_id, canal.id, prefijo, segundos, segundos_bots)
        self.rules = {r["channel_id"]: r for r in await self.db.all_autodelete()}
        await interaction.response.send_message(
            f"✅ En {canal.mention} se borrarán los mensajes que empiecen por `{prefijo}` tras {segundos} s"
            + (f" y las respuestas de otros bots tras {segundos_bots} s." if segundos_bots else "."),
            ephemeral=True,
        )

    @group.command(name="desactivar", description="Deja de borrar comandos en un canal")
    async def disable(self, interaction: discord.Interaction, canal: discord.TextChannel | None = None):
        canal = canal or interaction.channel
        ok = await self.db.remove_autodelete(canal.id)
        self.rules.pop(canal.id, None)
        await interaction.response.send_message(
            f"✅ Desactivado en {canal.mention}." if ok else "Ese canal no tenía autoborrado.", ephemeral=True
        )


async def setup(bot):
    await bot.add_cog(AutoDelete(bot))

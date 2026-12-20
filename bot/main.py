import asyncio
import logging

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from bot import config
from bot.db import Database

log = logging.getLogger("bot")

EXTENSIONS = ("bot.cogs.general", "bot.cogs.tickets", "bot.cogs.welcome", "bot.cogs.autodelete", "bot.cogs.events", "bot.cogs.economy", "bot.cogs.split", "bot.cogs.backup", "bot.cogs.links", "bot.cogs.regear", "bot.cogs.guildwatch", "bot.cogs.tempvoice", "bot.cogs.security")
# Desactivados desde v1.6.0 (comunidad de gankeo): splitthreads, killfeed, activity (split vuelve en v1.8.0). El código sigue en bot/cogs/.


class Bot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True  # necesario para las transcripciones
        intents.members = config.MEMBERS_INTENT  # necesario para detectar quién entra (bienvenida)
        super().__init__(command_prefix=commands.when_mentioned, intents=intents)
        self.db = Database(config.DB_PATH)
        self.tree.on_error = self.on_app_command_error

    async def setup_hook(self) -> None:
        await self.db.connect()
        for ext in EXTENSIONS:
            await self.load_extension(ext)
        # Un fallo puntual de red al sincronizar no debe impedir que el bot arranque:
        # los comandos ya registrados en Discord siguen funcionando.
        try:
            if config.GUILD_ID:
                guild = discord.Object(id=config.GUILD_ID)
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
                log.info("%d comandos sincronizados en el servidor %s", len(synced), config.GUILD_ID)
            else:
                synced = await self.tree.sync()
                log.info("%d comandos sincronizados globalmente (pueden tardar en aparecer)", len(synced))
        except (discord.HTTPException, aiohttp.ClientError, asyncio.TimeoutError) as e:
            log.warning("No pude sincronizar los comandos (%s); sigo con los ya registrados", e)

    async def on_ready(self) -> None:
        log.info("Conectado como %s (id %s) en %d servidor(es)", self.user, self.user.id, len(self.guilds))

    async def close(self) -> None:
        await self.db.close()
        await super().close()

    async def on_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        original = getattr(error, "original", error)
        if isinstance(error, app_commands.MissingPermissions):
            msg = "No tienes permisos para usar este comando."
        elif isinstance(error, app_commands.BotMissingPermissions):
            msg = "Me faltan permisos: " + ", ".join(error.missing_permissions)
        elif isinstance(error, app_commands.NoPrivateMessage):
            msg = "Este comando solo funciona dentro de un servidor."
        elif isinstance(error, app_commands.CheckFailure):
            msg = str(error) or "No puedes usar este comando aquí."
        elif isinstance(original, discord.Forbidden):
            msg = "No tengo permisos para hacer eso. Revisa que mi rol tenga los permisos necesarios."
        else:
            log.exception("Error en el comando %s", interaction.command and interaction.command.name, exc_info=error)
            msg = "Ocurrió un error inesperado."
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)


def main() -> None:
    discord.utils.setup_logging(level=logging.INFO)
    if not config.TOKEN:
        raise SystemExit("Falta DISCORD_TOKEN en el archivo .env")
    Bot().run(config.TOKEN, log_handler=None)


if __name__ == "__main__":
    main()

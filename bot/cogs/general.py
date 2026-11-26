import discord
from discord import app_commands
from discord.ext import commands


class General(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="ping", description="Muestra la latencia del bot")
    async def ping(self, interaction: discord.Interaction):
        await interaction.response.send_message(f"🏓 Pong! {round(self.bot.latency * 1000)} ms", ephemeral=True)

    @app_commands.command(name="ayuda", description="Lista de comandos del bot")
    async def ayuda(self, interaction: discord.Interaction):
        embed = discord.Embed(title="📖 Comandos", color=discord.Color.blurple())
        embed.add_field(
            name="Configuración (admins)",
            value=(
                "`/tickets config` — categoría, rol de staff y canal de logs\n"
                "`/tickets tipo-agregar` · `/tickets tipo-quitar` · `/tickets tipos`\n"
                "`/tickets panel` — publica el panel para abrir tickets"
            ),
            inline=False,
        )
        embed.add_field(
            name="Dentro de un ticket",
            value=(
                "`/ticket agregar` · `/ticket quitar` — sumar o sacar a alguien\n"
                "`/ticket renombrar` · `/ticket cerrar`"
            ),
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(General(bot))

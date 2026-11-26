"""Canales de voz temporales: al entrar en «➕ Crear canal» el bot crea un canal para esa persona y la mueve dentro.

- El canal se crea en la misma categoría que el de entrada, con sus mismos permisos (lo ven y entran los mismos
  roles) más el bot de música. Quien lo crea es su dueño: puede cambiar nombre y límite, mover y silenciar.
- En el chat del canal aparece un panel con botones: cerrar/abrir, ocultar/mostrar, límite, nombre, dejar entrar,
  echar y pasar la propiedad. Solo lo usa el dueño (o quien tenga Gestionar canales en el servidor).
- Si el dueño se va y queda gente, la propiedad pasa a quien lleve más tiempo dentro. Cuando se vacía, se borra.
- Cada persona tiene como mucho un canal: si ya tiene uno, se la mueve a ese.
- Los canales se guardan en la tabla temp_voice; al arrancar se borran los que quedaron vacíos.
"""
import asyncio
import logging
import time

import discord
from discord.ext import commands

from bot import config

log = logging.getLogger("bot.tempvoice")
SCHEMA = """
CREATE TABLE IF NOT EXISTS temp_voice (
    channel_id INTEGER PRIMARY KEY,
    owner_id   INTEGER NOT NULL,
    created_at REAL    NOT NULL
);
"""
OWNER = discord.PermissionOverwrite(view_channel=True, connect=True, speak=True, stream=True,
                                    use_voice_activation=True, priority_speaker=True, manage_channels=True,
                                    move_members=True, mute_members=True, deafen_members=True)
GUEST = discord.PermissionOverwrite(view_channel=True, connect=True, speak=True, stream=True,
                                    use_voice_activation=True)
COLOR = 0x5865F2


class TempError(Exception):
    pass


class NameModal(discord.ui.Modal, title="Nombre del canal"):
    def __init__(self, cog: "TempVoice", current: str):
        super().__init__(timeout=300)
        self.cog = cog
        self.name = discord.ui.TextInput(label="Nombre", default=current, min_length=1, max_length=90)
        self.add_item(self.name)

    async def on_submit(self, interaction: discord.Interaction):
        await self.cog.run(interaction, lambda ch: self.cog.rename(ch, self.name.value.strip()))


class LimitModal(discord.ui.Modal, title="Límite de personas"):
    def __init__(self, cog: "TempVoice", current: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.limit = discord.ui.TextInput(label="Plazas (0 = sin límite, máx. 99)", default=str(current),
                                          min_length=1, max_length=2)
        self.add_item(self.limit)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            n = int(self.limit.value)
            if not 0 <= n <= 99:
                raise ValueError
        except ValueError:
            await interaction.response.send_message("Pon un número del 0 al 99.", ephemeral=True)
            return
        await self.cog.run(interaction, lambda ch: self.cog.set_limit(ch, n))


class PickView(discord.ui.View):
    """Menú privado para elegir a una persona (dejar entrar, echar, pasar la propiedad)."""

    def __init__(self, cog: "TempVoice", action: str, placeholder: str):
        super().__init__(timeout=120)
        self.cog, self.action = cog, action
        select = discord.ui.UserSelect(placeholder=placeholder, min_values=1, max_values=1)
        select.callback = self.picked
        self.select = select
        self.add_item(select)

    async def picked(self, interaction: discord.Interaction):
        user = self.select.values[0]
        member = user if isinstance(user, discord.Member) else interaction.guild.get_member(user.id)
        if not member:
            await interaction.response.edit_message(content="Esa persona no está en el servidor.", view=None)
            return
        fn = {"permit": self.cog.permit, "kick": self.cog.kick, "transfer": self.cog.transfer}[self.action]
        await self.cog.run(interaction, lambda ch: fn(ch, member), edit=True)


class Panel(discord.ui.View):
    """Panel persistente en el chat de cada canal temporal (el canal sale de interaction.channel)."""

    def __init__(self, cog: "TempVoice"):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Cerrar", emoji="🔒", style=discord.ButtonStyle.secondary, custom_id="tv:lock", row=0)
    async def lock(self, interaction, button):
        await self.cog.run(interaction, lambda ch: self.cog.set_roles(ch, connect=False))

    @discord.ui.button(label="Abrir", emoji="🔓", style=discord.ButtonStyle.secondary, custom_id="tv:unlock", row=0)
    async def unlock(self, interaction, button):
        await self.cog.run(interaction, lambda ch: self.cog.set_roles(ch, connect=True))

    @discord.ui.button(label="Ocultar", emoji="🙈", style=discord.ButtonStyle.secondary, custom_id="tv:hide", row=0)
    async def hide(self, interaction, button):
        await self.cog.run(interaction, lambda ch: self.cog.set_roles(ch, view=False))

    @discord.ui.button(label="Mostrar", emoji="👁️", style=discord.ButtonStyle.secondary, custom_id="tv:show", row=0)
    async def show(self, interaction, button):
        await self.cog.run(interaction, lambda ch: self.cog.set_roles(ch, view=True))

    @discord.ui.button(label="Nombre", emoji="✏️", style=discord.ButtonStyle.primary, custom_id="tv:name", row=1)
    async def name(self, interaction, button):
        if await self.cog.check(interaction):
            await interaction.response.send_modal(NameModal(self.cog, interaction.channel.name))

    @discord.ui.button(label="Límite", emoji="👥", style=discord.ButtonStyle.primary, custom_id="tv:limit", row=1)
    async def limit(self, interaction, button):
        if await self.cog.check(interaction):
            await interaction.response.send_modal(LimitModal(self.cog, interaction.channel.user_limit))

    @discord.ui.button(label="Dejar entrar", emoji="✅", style=discord.ButtonStyle.success, custom_id="tv:permit", row=2)
    async def permit(self, interaction, button):
        await self.cog.ask_member(interaction, "permit", "¿A quién dejas entrar (aunque esté cerrado)?")

    @discord.ui.button(label="Echar", emoji="🚫", style=discord.ButtonStyle.danger, custom_id="tv:kick", row=2)
    async def kick(self, interaction, button):
        await self.cog.ask_member(interaction, "kick", "¿A quién echas? No podrá volver a entrar")

    @discord.ui.button(label="Pasar dueño", emoji="👑", style=discord.ButtonStyle.secondary, custom_id="tv:transfer",
                       row=2)
    async def transfer(self, interaction, button):
        await self.cog.ask_member(interaction, "transfer", "¿Quién será el nuevo dueño? (tiene que estar dentro)")


class TempVoice(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self.panel = Panel(self)
        self._creating: set[int] = set()  # quién tiene un canal a medio crear (evita duplicados)
        self._lock = asyncio.Lock()

    async def cog_load(self):
        await self.db.conn.executescript(SCHEMA)
        await self.db.conn.commit()
        self.bot.add_view(self.panel)
        if config.TEMPVOICE_LOBBY_ID:
            self.bot.loop.create_task(self.startup())

    # ------------------------------------------------ datos

    async def owner_of(self, channel_id: int) -> int | None:
        row = await self.db._one("SELECT owner_id FROM temp_voice WHERE channel_id = ?", (channel_id,))
        return row["owner_id"] if row else None

    async def set_owner(self, channel_id: int, owner_id: int) -> None:
        await self.db.conn.execute("UPDATE temp_voice SET owner_id = ? WHERE channel_id = ?", (owner_id, channel_id))
        await self.db.conn.commit()

    async def forget(self, channel_id: int) -> None:
        await self.db.conn.execute("DELETE FROM temp_voice WHERE channel_id = ?", (channel_id,))
        await self.db.conn.commit()

    # ------------------------------------------------ ciclo de vida

    async def startup(self) -> None:
        """Al arrancar: borra los canales temporales que quedaron vacíos y atiende a quien espere en la entrada."""
        await self.bot.wait_until_ready()
        for row in await self.db._all("SELECT channel_id FROM temp_voice"):
            ch = self.bot.get_channel(row["channel_id"])
            if not isinstance(ch, discord.VoiceChannel):
                await self.forget(row["channel_id"])
            elif not [m for m in ch.members if not m.bot]:
                await self.delete(ch)
        lobby = self.bot.get_channel(config.TEMPVOICE_LOBBY_ID)
        if isinstance(lobby, discord.VoiceChannel):
            for m in lobby.members:
                if not m.bot:
                    await self.create_for(m, lobby)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState,
                                    after: discord.VoiceState):
        if member.bot or before.channel == after.channel or not config.TEMPVOICE_LOBBY_ID:
            return
        if after.channel and after.channel.id == config.TEMPVOICE_LOBBY_ID:
            await self.create_for(member, after.channel)
        if before.channel and await self.owner_of(before.channel.id) is not None:
            await self.left(before.channel, member)

    async def create_for(self, member: discord.Member, lobby: discord.VoiceChannel) -> None:
        if member.id in self._creating:
            return
        self._creating.add(member.id)
        try:
            row = await self.db._one("SELECT channel_id FROM temp_voice WHERE owner_id = ?", (member.id,))
            existing = row and self.bot.get_channel(row["channel_id"])
            if isinstance(existing, discord.VoiceChannel):  # ya tiene uno: a ese
                await member.move_to(existing, reason="Ya tiene un canal temporal")
                return
            if row:
                await self.forget(row["channel_id"])
            overwrites = dict(lobby.overwrites)
            for bot_id in config.MUSIC_BOT_IDS:
                music = member.guild.get_member(bot_id)
                if music:
                    overwrites[music] = GUEST
            overwrites[member.guild.me] = discord.PermissionOverwrite(view_channel=True, connect=True,
                                                                      manage_channels=True, move_members=True)
            overwrites[member] = OWNER
            ch = await member.guild.create_voice_channel(
                f"🔊 {member.display_name}"[:100], category=lobby.category, overwrites=overwrites,
                bitrate=lobby.bitrate, position=lobby.position + 1,
                reason=f"Canal temporal de {member}")
            await self.db.conn.execute("INSERT OR REPLACE INTO temp_voice VALUES (?, ?, ?)",
                                       (ch.id, member.id, time.time()))
            await self.db.conn.commit()
            log.info("Canal temporal %s creado para %s", ch.id, member)
            try:
                await member.move_to(ch, reason="Canal temporal")
            except discord.HTTPException:  # ya se había salido de la entrada
                await self.delete(ch)
                return
            await self.send_panel(ch, member)
        except discord.HTTPException as e:
            log.warning("No pude crear el canal temporal de %s: %s", member, e)
        finally:
            self._creating.discard(member.id)

    async def send_panel(self, ch: discord.VoiceChannel, owner: discord.Member) -> None:
        e = discord.Embed(title="🎛️ Tu canal temporal", color=COLOR, description=(
            f"{owner.mention}, este canal es tuyo. Se borra solo cuando se quede vacío.\n\n"
            "🔒 **Cerrar** / 🔓 **Abrir**: que nadie más pueda entrar (los de dentro pueden volver).\n"
            "🙈 **Ocultar** / 👁️ **Mostrar**: que no se vea en la lista.\n"
            "✏️ **Nombre** · 👥 **Límite** de plazas.\n"
            "✅ **Dejar entrar** a alguien aunque esté cerrado · 🚫 **Echar** a alguien.\n"
            "👑 **Pasar dueño** a alguien de dentro.\n\n"
            "También puedes mover y silenciar a la gente desde Discord."))
        try:
            await ch.send(content=owner.mention, embed=e, view=self.panel,
                          allowed_mentions=discord.AllowedMentions(users=[owner]))
        except discord.HTTPException as ex:
            log.warning("No pude mandar el panel al canal %s: %s", ch.id, ex)

    async def left(self, ch: discord.VoiceChannel, member: discord.Member) -> None:
        async with self._lock:
            owner_id = await self.owner_of(ch.id)
            if owner_id is None:
                return
            people = [m for m in ch.members if not m.bot]
            if not people:
                await self.delete(ch)
                return
            if member.id == owner_id:  # se va el dueño: pasa al que más tiempo lleva dentro
                heir = people[0]
                await self._give(ch, heir, member)
                try:
                    await ch.send(f"👑 {member.display_name} se ha ido: ahora el canal es de {heir.mention}.",
                                  allowed_mentions=discord.AllowedMentions(users=[heir]))
                except discord.HTTPException:
                    pass

    async def delete(self, ch: discord.VoiceChannel) -> None:
        try:
            await ch.delete(reason="Canal temporal vacío")
            log.info("Canal temporal %s borrado (vacío)", ch.id)
        except discord.NotFound:
            pass
        except discord.HTTPException as e:
            log.warning("No pude borrar el canal temporal %s: %s", ch.id, e)
            return
        await self.forget(ch.id)

    async def _give(self, ch: discord.VoiceChannel, new: discord.Member, old: discord.abc.Snowflake | None) -> None:
        overwrites = dict(ch.overwrites)
        if old is not None:
            target = ch.guild.get_member(old.id) or old
            if target in overwrites:
                overwrites[target] = GUEST
        overwrites[new] = OWNER
        await ch.edit(overwrites=overwrites, reason=f"Nuevo dueño: {new}")
        await self.set_owner(ch.id, new.id)

    # ------------------------------------------------ panel

    async def check(self, interaction: discord.Interaction) -> bool:
        ch = interaction.channel
        owner_id = await self.owner_of(ch.id) if ch else None
        if owner_id is None:
            await interaction.response.send_message("Este ya no es un canal temporal.", ephemeral=True)
            return False
        user = interaction.user
        if user.id != owner_id and not (isinstance(user, discord.Member) and user.guild_permissions.manage_channels):
            await interaction.response.send_message(f"Solo el dueño del canal (<@{owner_id}>) puede usar esto.",
                                                    ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
            return False
        return True

    async def ask_member(self, interaction: discord.Interaction, action: str, placeholder: str) -> None:
        if await self.check(interaction):
            await interaction.response.send_message(view=PickView(self, action, placeholder), ephemeral=True)

    async def run(self, interaction: discord.Interaction, fn, edit: bool = False) -> None:
        if not await self.check(interaction):
            return
        try:
            msg = await fn(interaction.channel)
        except TempError as e:
            msg = f"⚠️ {e}"
        except discord.HTTPException as e:
            log.warning("Panel de voz temporal: %s", e)
            msg = "⚠️ Discord no me dejó hacerlo. Prueba otra vez en un momento."
        if edit:
            await interaction.response.edit_message(content=msg, view=None)
        else:
            await interaction.response.send_message(msg, ephemeral=True)

    async def set_roles(self, ch: discord.VoiceChannel, view: bool | None = None,
                        connect: bool | None = None) -> str:
        overwrites = dict(ch.overwrites)
        lobby = self.bot.get_channel(config.TEMPVOICE_LOBBY_ID)
        base = lobby.overwrites if isinstance(lobby, discord.VoiceChannel) else {}
        roles = [r for r, ow in base.items() if isinstance(r, discord.Role) and ow.view_channel]
        if not roles:
            roles = [ch.guild.default_role]
        for role in roles:
            ow = overwrites.get(role, discord.PermissionOverwrite())
            if view is not None:
                ow.view_channel = view
            if connect is not None:
                ow.connect = connect
            overwrites[role] = ow
        for m in ch.members:  # los de dentro pueden volver aunque se cierre
            if not m.bot and m not in overwrites:
                overwrites[m] = GUEST
        await ch.edit(overwrites=overwrites, reason="Panel del canal temporal")
        if connect is False:
            return "🔒 Canal cerrado: solo pueden entrar los que ya están y a quien dejes entrar."
        if connect:
            return "🔓 Canal abierto."
        return "🙈 Canal oculto." if view is False else "👁️ Canal visible otra vez."

    async def rename(self, ch: discord.VoiceChannel, name: str) -> str:
        await ch.edit(name=name[:100], reason="Panel del canal temporal")
        return f"✏️ Nombre cambiado a **{discord.utils.escape_markdown(name[:100])}**. (Discord deja cambiarlo 2 veces cada 10 min.)"

    async def set_limit(self, ch: discord.VoiceChannel, n: int) -> str:
        await ch.edit(user_limit=n, reason="Panel del canal temporal")
        return f"👥 Límite: **{n}**." if n else "👥 Sin límite."

    async def permit(self, ch: discord.VoiceChannel, member: discord.Member) -> str:
        await ch.set_permissions(member, overwrite=GUEST, reason="Dejar entrar (panel)")
        return f"✅ {member.mention} puede entrar."

    async def kick(self, ch: discord.VoiceChannel, member: discord.Member) -> str:
        if member.id == await self.owner_of(ch.id):
            raise TempError("No puedes echarte a ti mismo.")
        if member.bot:
            raise TempError("A los bots no se les echa desde aquí.")
        await ch.set_permissions(member, connect=False, view_channel=True, reason="Echar (panel)")
        if member.voice and member.voice.channel == ch:
            await member.move_to(None, reason="Echado del canal temporal")
        return f"🚫 {member.mention} fuera; ya no puede volver a entrar."

    async def transfer(self, ch: discord.VoiceChannel, member: discord.Member) -> str:
        if member.bot or not (member.voice and member.voice.channel == ch):
            raise TempError("El nuevo dueño tiene que estar dentro del canal.")
        old = await self.owner_of(ch.id)
        if member.id == old:
            raise TempError("Ya eres el dueño.")
        await self._give(ch, member, discord.Object(id=old))
        try:
            await ch.send(f"👑 Ahora el canal es de {member.mention}.",
                          allowed_mentions=discord.AllowedMentions(users=[member]))
        except discord.HTTPException:
            pass
        return f"👑 Has pasado el canal a {member.mention}."


async def setup(bot):
    await bot.add_cog(TempVoice(bot))

"""Hilos de reparto automáticos en #splits, según si la actividad se hizo de verdad (voz).

- Cuando una actividad empieza (y queda cerrada), cada minuto se mira si sus apuntados con rol están juntos en un
  mismo canal de voz: al menos la mitad (mínimo 2; 1 si solo había 1). Los minutos se ACUMULAN, así que una salida
  puntual de la llamada no reinicia la cuenta. Se mira hasta WATCH_HOURS después de la hora de inicio.
- Al llegar a MIN_MINUTES minutos juntos, se publica en #splits «Actividad · fecha hora» con quién estaba, se abre
  un hilo con ese nombre, se escribe «.» y un mensaje con botones para el dueño:
    💰 Repartir (enlace a la página del reparto; el anuncio sale en este hilo) · 🚫 Sin split · ❌ No se hizo ·
    ↩️ Pendiente (deshace las dos anteriores).
- El mensaje de #splits enseña el estado (pendiente, repartido, sin split, no se hizo) y lleva una reacción
  (✅ la pone el reparto; 🚫 y ❌ estas marcas), para ver desde el canal qué actividades tienen split y cuáles no.
"""
import asyncio
import json
import logging
import math
import time
from datetime import datetime

import discord
from discord.ext import commands, tasks

from bot import config

log = logging.getLogger("bot.splitthreads")
MIN_MINUTES = 10           # minutos juntos (acumulados) para darla por hecha
WATCH_HOURS = 6            # se vigila la voz hasta 6 h después de empezar
STATUS_DAYS = 14           # se repinta el estado de los hilos de las últimas 2 semanas
COLORS = {"pending": 0xF1C40F, "split_pending": 0x3498DB, "paid": 0x57F287, "no_split": 0x99AAB5, "skip": 0xED4245}
REACT = {"no_split": "🚫", "skip": "❌"}


def local_tz():
    from bot.cogs.events import local_tz as tz
    return tz()


def when_text(ts: int) -> str:
    return datetime.fromtimestamp(ts, local_tz()).strftime("%d/%m/%Y %H:%M")


class ThreadButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r"spt:(?P<eid>\d+):(?P<act>pay|nosplit|skip|reset)"):
    LABELS = {"pay": ("Repartir", "💰", discord.ButtonStyle.success),
              "nosplit": ("Sin split", "🚫", discord.ButtonStyle.secondary),
              "skip": ("No se hizo", "❌", discord.ButtonStyle.danger),
              "reset": ("Pendiente", "↩️", discord.ButtonStyle.secondary)}

    def __init__(self, eid: int, act: str):
        self.eid, self.act = eid, act
        label, emoji, style = self.LABELS[act]
        super().__init__(discord.ui.Button(label=label, emoji=emoji, style=style, custom_id=f"spt:{eid}:{act}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["eid"]), match["act"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("SplitThreads").button(interaction, self.eid, self.act)


def control_view(eid: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for act in ("pay", "nosplit", "skip", "reset"):
        view.add_item(ThreadButton(eid, act))
    return view


class SplitThreads(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self._lock = asyncio.Lock()

    async def cog_load(self):
        async with self.db.conn.execute("PRAGMA table_info(events)") as cur:
            cols = {r["name"] for r in await cur.fetchall()}
        for col, decl in (("voice_minutes", "INTEGER NOT NULL DEFAULT 0"),  # minutos juntos en voz (acumulados)
                          ("voice_users", "TEXT"),          # JSON: apuntados vistos juntos en voz
                          ("voice_channel_seen", "INTEGER"),  # canal de voz donde más tiempo estuvieron
                          ("split_post_id", "INTEGER"),     # mensaje en #splits (= id del hilo)
                          ("split_ctrl_id", "INTEGER"),     # mensaje con los botones dentro del hilo
                          ("split_status_shown", "TEXT")):  # último estado pintado
            if col not in cols:
                await self.db.conn.execute(f"ALTER TABLE events ADD COLUMN {col} {decl}")
        await self.db.conn.commit()
        self.bot.add_dynamic_items(ThreadButton)
        self.watch.start()

    async def cog_unload(self):
        self.watch.cancel()
        self.bot.remove_dynamic_items(ThreadButton)

    @property
    def guild(self) -> discord.Guild | None:
        return self.bot.get_guild(config.GUILD_ID) if config.GUILD_ID else (self.bot.guilds or [None])[0]

    # ------------------------------------------------ vigilar la voz

    @tasks.loop(minutes=1)
    async def watch(self):
        try:
            async with self._lock:
                await self.check_voice()
                await self.refresh_statuses()
        except Exception:
            log.exception("Fallo vigilando las actividades para los hilos de reparto")

    @watch.before_loop
    async def before(self):
        await self.bot.wait_until_ready()

    async def check_voice(self) -> None:
        guild = self.guild
        if not guild or not config.SPLITS_CHANNEL_ID:
            return
        now = int(time.time())
        rows = await self.db._all(
            "SELECT * FROM events WHERE guild_id = ? AND status = 'closed' AND split_post_id IS NULL "
            "AND split_skip = 0 AND no_split = 0 AND start_ts <= ? AND start_ts > ?",
            (guild.id, now, now - WATCH_HOURS * 3600))
        voices = [c for c in guild.voice_channels + list(guild.stage_channels) if c.members]
        for ev in rows:
            if await self.db.split_of(ev["id"]):
                continue
            roster = {r["user_id"] for r in await self.db._all(
                "SELECT user_id FROM event_roster WHERE event_id = ? AND role_idx >= 0", (ev["id"],))}
            if not roster:
                continue
            need = len(roster) if len(roster) == 1 else max(2, math.ceil(len(roster) / 2))
            best, best_ch = set(), None
            for ch in voices:
                here = {m.id for m in ch.members if not m.bot} & roster
                if len(here) > len(best):
                    best, best_ch = here, ch
            if len(best) < need:
                continue
            seen = set(json.loads(ev["voice_users"] or "[]")) | best
            minutes = (ev["voice_minutes"] or 0) + 1
            await self.db.conn.execute(
                "UPDATE events SET voice_minutes = ?, voice_users = ?, voice_channel_seen = ? WHERE id = ?",
                (minutes, json.dumps(sorted(seen)), best_ch.id, ev["id"]))
            await self.db.conn.commit()
            if minutes >= MIN_MINUTES:
                ev = await self.db.get_event(ev["id"])
                await self.post(ev, roster)

    # ------------------------------------------------ publicar en #splits

    def thread_name(self, ev: dict) -> str:
        return f"{ev['title']} · {when_text(ev['start_ts'])}"[:100]

    async def state(self, ev: dict) -> tuple[str, str]:
        sp = await self.db._one("SELECT * FROM event_splits WHERE event_id = ? AND status IN ('pending', 'paid') "
                                "ORDER BY id DESC LIMIT 1", (ev["id"],))
        if sp:
            if sp["status"] == "pending":
                return "split_pending", f"⏳ Repartido · se abona <t:{int(sp['credit_at'])}:R> · total {sp['total']:,}".replace(",", ".")
            return "paid", f"✅ Repartido · total {sp['total']:,}".replace(",", ".")
        if ev["split_skip"]:
            return "skip", "❌ No se hizo"
        if ev["no_split"]:
            return "no_split", "🚫 Sin split"
        return "pending", "💰 Pendiente de split"

    async def post_embed(self, ev: dict, roster: set[int] | None = None) -> tuple[discord.Embed, str]:
        if roster is None:
            roster = {r["user_id"] for r in await self.db._all(
                "SELECT user_id FROM event_roster WHERE event_id = ? AND role_idx >= 0", (ev["id"],))}
        seen = set(json.loads(ev["voice_users"] or "[]"))
        key, status = await self.state(ev)
        e = discord.Embed(title=f"⚔️ {ev['title']}", color=COLORS[key], description=(
            f"📅 **{when_text(ev['start_ts'])}** (<t:{ev['start_ts']}:R>)\n"
            f"🎙️ Juntos en voz **{ev['voice_minutes']} min**"
            + (f" en <#{ev['voice_channel_seen']}>" if ev["voice_channel_seen"] else "") + "\n\n"
            f"**Estado:** {status}"))
        present = [f"<@{u}>" for u in sorted(seen)]
        absent = [f"<@{u}>" for u in sorted(roster - seen)]
        e.add_field(name=f"✅ Estuvieron en voz ({len(present)})", value=" ".join(present)[:1024] or "—", inline=False)
        if absent:
            e.add_field(name=f"❔ Apuntados que no se vieron en voz ({len(absent)})", value=" ".join(absent)[:1024],
                        inline=False)
        e.set_footer(text=f"Actividad #{ev['id']}")
        return e, key

    async def post(self, ev: dict, roster: set[int]) -> None:
        channel = self.bot.get_channel(config.SPLITS_CHANNEL_ID)
        if not isinstance(channel, discord.TextChannel):
            return
        embed, key = await self.post_embed(ev, roster)
        try:
            msg = await channel.send(content=f"**{self.thread_name(ev)}**", embed=embed,
                                     allowed_mentions=discord.AllowedMentions.none())
            thread = await msg.create_thread(name=self.thread_name(ev), auto_archive_duration=10080,
                                             reason=f"Reparto de la actividad #{ev['id']}")
            await thread.send(".")
            ctrl = await thread.send(
                f"<@{channel.guild.owner_id}> la actividad se hizo (estuvieron **{ev['voice_minutes']} min** juntos en "
                "voz). Cuando quieras: **💰 Repartir**, o márcala **🚫 Sin split** / **❌ No se hizo**.",
                view=control_view(ev["id"]), allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as e:
            log.warning("No pude abrir el hilo de reparto de la actividad %s: %s", ev["id"], e)
            return
        await self.db.conn.execute(
            "UPDATE events SET split_post_id = ?, split_ctrl_id = ?, split_thread = ?, split_status_shown = ? "
            "WHERE id = ?", (msg.id, ctrl.id, thread.id, key, ev["id"]))
        await self.db.conn.commit()
        log.info("Hilo de reparto abierto para la actividad %s (%s)", ev["id"], self.thread_name(ev))

    async def refresh(self, ev: dict, force: bool = False) -> None:
        """Repinta el estado del mensaje de #splits y sus reacciones si ha cambiado."""
        if not ev.get("split_post_id"):
            return
        channel = self.bot.get_channel(config.SPLITS_CHANNEL_ID)
        if not isinstance(channel, discord.TextChannel):
            return
        embed, key = await self.post_embed(ev)
        if key == ev.get("split_status_shown") and not force:
            return
        msg = channel.get_partial_message(ev["split_post_id"])
        try:
            await msg.edit(embed=embed)
            old = ev.get("split_status_shown")
            if old in REACT and old != key:
                await msg.remove_reaction(REACT[old], self.bot.user)
            if key in REACT:
                await msg.add_reaction(REACT[key])
        except discord.NotFound:
            await self.db.conn.execute("UPDATE events SET split_post_id = NULL WHERE id = ?", (ev["id"],))
        except discord.HTTPException as e:
            log.warning("No pude repintar el hilo de reparto de la actividad %s: %s", ev["id"], e)
            return
        await self.db.conn.execute("UPDATE events SET split_status_shown = ? WHERE id = ?", (key, ev["id"]))
        await self.db.conn.commit()

    async def refresh_statuses(self) -> None:
        rows = await self.db._all("SELECT * FROM events WHERE split_post_id IS NOT NULL AND start_ts > ?",
                                  (int(time.time()) - STATUS_DAYS * 86400,))
        for ev in rows:
            await self.refresh(ev)

    # ------------------------------------------------ botones del hilo

    async def button(self, interaction: discord.Interaction, eid: int, act: str) -> None:
        guild = interaction.guild
        if not guild or interaction.user.id != guild.owner_id:
            await interaction.response.send_message("Solo el dueño del servidor gestiona los repartos.", ephemeral=True)
            return
        ev = await self.db.get_event(eid)
        if not ev or ev["guild_id"] != guild.id:
            await interaction.response.send_message("Esa actividad ya no existe.", ephemeral=True)
            return
        split = await self.db.split_of(eid)
        if act == "pay":
            if split:
                await interaction.response.send_message("Esta actividad ya está repartida.", ephemeral=True)
                return
            if ev["status"] != "closed":
                await interaction.response.send_message("La actividad no está cerrada (¿cancelada?).", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True)
            if isinstance(interaction.channel, discord.Thread):
                await self.db.conn.execute("UPDATE events SET split_thread = ?, split_skip = 0, no_split = 0 "
                                           "WHERE id = ?", (interaction.channel.id, eid))
                await self.db.conn.commit()
            web = self.bot.get_cog("Events").web
            base = await web.public_url()
            if not base:
                await interaction.followup.send("La web no está disponible ahora mismo. Prueba en un minuto.",
                                                ephemeral=True)
                return
            url = f"{base}/login?t={web.sign(interaction.user.id, 15 * 60)}&go=split-{eid}"
            view = discord.ui.View()
            view.add_item(discord.ui.Button(label=f"Repartir «{ev['title']}»"[:80], url=url, emoji="💰"))
            msg = await interaction.followup.send("Enlace **personal** a la página del reparto. El anuncio saldrá "
                                                  "en este hilo. Se borra en 60 s.", view=view, ephemeral=True,
                                                  wait=True)
            try:
                await msg.delete(delay=60)
            except discord.HTTPException:
                pass
            await self.refresh(await self.db.get_event(eid), force=True)
            return
        if split and act in ("nosplit", "skip"):
            await interaction.response.send_message("Ya está repartida: deshaz el reparto en la web (Splits → "
                                                    "registro) antes de marcarla así.", ephemeral=True)
            return
        skip, nosplit = {"nosplit": (0, 1), "skip": (1, 0), "reset": (0, 0)}[act]
        await self.db.conn.execute("UPDATE events SET split_skip = ?, no_split = ? WHERE id = ?", (skip, nosplit, eid))
        await self.db.conn.commit()
        log.info("Actividad %s marcada «%s» desde su hilo por %s", eid, act, interaction.user)
        text = {"nosplit": "🚫 Marcada **sin split**: se hizo (cuenta la asistencia) pero no se reparte.",
                "skip": "❌ Marcada como **no se hizo**: fuera de los repartos y de la asistencia.",
                "reset": "↩️ Vuelve a estar **pendiente de split**."}[act]
        await interaction.response.send_message(text, ephemeral=True)
        await self.refresh(await self.db.get_event(eid), force=True)


async def setup(bot):
    await bot.add_cog(SplitThreads(bot))

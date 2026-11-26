"""Eventos estilo Raid-Helper: plantillas (se crean en la web), anuncio con mención a los roles y apuntarse por rol.

- Las plantillas solo las crean quienes tienen el rol EVENTS_ROLE_ID (Organizador).
- Cualquiera que vea el canal de la plantilla puede crear un evento con ella.
- El mensaje del evento lleva un botón por rol + Tentativo / Ausente / Desapuntarme.
- REMIND_MINUTES antes se avisa a los apuntados y al empezar se cierran las inscripciones.
"""
import asyncio
import io
import json
import logging
import time
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot import config, weaponemoji
from bot.net import NET_ERRORS, retry
from bot.web import WebServer

log = logging.getLogger("bot.events")

TENTATIVE, ABSENT = -1, -2
MAX_ROLES = 20  # 4 filas de 5 botones; la 5.ª fila es Tentativo / Ausente / Desapuntarme
GREY = 0x4F545C
VOICE_EMPTY_AFTER = 20 * 60  # tras empezar, el canal de voz de la actividad se borra en cuanto se queda vacío
VOICE_MAX_AGE = 12 * 3600    # y como muy tarde a las 12 h, aunque quede alguien
CLOSED_GRACE = 2 * 3600  # segundos que se queda en #content una actividad tras empezar (ya cerrada) antes de borrarla
CANCELLED_GRACE = 60  # segundos que se ve «❌ CANCELADO» en #content antes de borrarse
LINK_MESSAGE_TTL = 30  # segundos que dura visible la respuesta de /eventos


def balanced_cols(n: int, max_cols: int) -> int:
    """Columnas para repartir n elementos en filas lo más parejas posible (4 → 2+2, 5 → 3+2, 6 → 3+3)."""
    if n <= 0:
        return max_cols
    rows = -(-n // max_cols)
    return -(-n // rows)


def mention_text(mention: list) -> str:
    out = []
    for m in mention:
        if m == "everyone":
            out.append("@everyone")
        elif m == "here":
            out.append("@here")
        else:
            out.append(f"<@&{int(m)}>")
    return " ".join(out)


def role_label(role: dict) -> str:
    return f"{role['emoji']} {role['name']}".strip()


def missing_slots(ev: dict, signups: list[dict]) -> list[tuple[dict, int]]:
    """Roles con plazas limitadas que no están llenos: [(rol, cuántos faltan)]. Los roles sin límite no cuentan."""
    out = []
    for idx, role in enumerate(json.loads(ev["roles"])):
        if role.get("max"):
            have = sum(1 for s in signups if s["role_idx"] == idx)
            if have < role["max"]:
                out.append((role, role["max"] - have))
    return out


def missing_text(missing: list[tuple[dict, int]]) -> str:
    return ", ".join(f"{n} {role_label(r)}" for r, n in missing)


def build_mainhand(role: dict, build: str | None) -> str | None:
    """Arma principal (id de familia) de la build elegida en ese rol."""
    if not build:
        return None
    b = next((b for b in role.get("builds") or [] if isinstance(b, dict) and b.get("name") == build), None)
    return ((b or {}).get("items") or {}).get("mainhand")


def weapon_icon(role: dict, signup: dict) -> str | None:
    """Emoji del arma principal de su build (si ya existe), con un espacio detrás."""
    e = weaponemoji.get(build_mainhand(role, signup.get("build")))
    return f"{e} " if e else None


def build_embed(ev: dict, signups: list[dict], leader: str) -> discord.Embed:
    roles = json.loads(ev["roles"])
    cancelled = ev["status"] == "cancelled"
    title = ev["title"] if not cancelled else f"❌ CANCELADO · {ev['title']}"
    embed = discord.Embed(
        title=title[:256], description=ev["description"][:4000] or None, color=GREY if cancelled else ev["color"],
    )
    ts = ev["start_ts"]
    in_roles = [s for s in signups if s["role_idx"] >= 0]
    number = {s["user_id"]: i + 1 for i, s in enumerate(in_roles)}  # orden de inscripción, como Raid-Helper

    gap = "\n\u200b\n\u200b"  # dos líneas en blanco al final de cada bloque: separa las filas por igual
    tentative = sum(1 for s in signups if s["role_idx"] == TENTATIVE)
    people_count = f"👥 {len(in_roles)}" + (f" (+{tentative})" if tentative else "")
    embed.add_field(name=f"🏳️ {leader}"[:256], value=f"📅 <t:{ts}:D>{gap}", inline=True)
    embed.add_field(name=people_count, value=f"🕙 <t:{ts}:t>{gap}", inline=True)
    embed.add_field(name="⏳", value=f"<t:{ts}:R>{gap}", inline=True)

    # Discord estira las filas incompletas y se descuadran: cada fila se rellena hasta 3 con huecos invisibles.
    # Límite de Discord: 25 campos (el relleno de la última fila cede primero).
    n = len(roles)
    cols = balanced_cols(n, 3)
    extra = sum(1 for i in (TENTATIVE, ABSENT) if any(s["role_idx"] == i for s in signups))
    last_pad = (3 - (n % cols or cols)) if n else 0
    blank = lambda: embed.add_field(name="\u200b", value="\u200b", inline=True)  # noqa: E731
    for idx, role in enumerate(roles):
        if idx and idx % cols == 0:
            for _ in range(3 - cols):
                blank()
        people = [s for s in in_roles if s["role_idx"] == idx]
        count = f"{len(people)}/{role['max']}" if role["max"] else str(len(people))
        icon = f"{role['emoji']} " if role["emoji"] else ""
        lines = [f"{weapon_icon(role, s) or icon}`{number[s['user_id']]}` **{discord.utils.escape_markdown(s['name'])}**"
                 + (f" · {discord.utils.escape_markdown(s['build'])}" if s.get("build") else "") for s in people]
        value = "\n".join(lines)
        if len(value) > 1000:
            value = value[:980].rsplit("\n", 1)[0] + "\n…"
        embed.add_field(name=f"{role_label(role)} ({count})"[:256], value=(value + gap) if value else "\u200b" + gap,
                        inline=True)
    if len(embed.fields) + last_pad + extra <= 25:
        for _ in range(last_pad):
            blank()

    for idx, label in ((TENTATIVE, "❓ Tentativo"), (ABSENT, "🚫 Ausente")):
        people = [discord.utils.escape_markdown(s["name"]) for s in signups if s["role_idx"] == idx]
        if people:
            value = ", ".join(people)
            embed.add_field(name=f"{label} ({len(people)})", value=value[:1024], inline=False)

    image = ev["image_url"]
    if image and image.startswith("/images/"):  # subida: va adjunta al mensaje
        image = f"attachment://{image[8:]}" if uploaded_image(image) else None
    if image:
        embed.set_image(url=image)
    footer = {"open": "Apúntate con los botones de abajo", "closed": "Inscripciones cerradas",
              "cancelled": "Evento cancelado"}[ev["status"]]
    embed.set_footer(text=f"Evento #{ev['id']} · {footer}")
    return embed


def uploaded_image(url: str | None) -> Path | None:
    """Ruta de una imagen subida desde la web (/images/<nombre>), si existe."""
    if not url or not url.startswith("/images/"):
        return None
    from bot.web import IMAGE_NAME, IMAGES
    name = url[8:]
    path = IMAGES / name
    return path if IMAGE_NAME.match(name) and path.exists() else None


def image_files(ev: dict) -> list[discord.File]:
    """Adjuntos que necesita el mensaje del evento (la imagen subida, si la hay)."""
    path = uploaded_image(ev["image_url"])
    return [discord.File(path, filename=path.name)] if path else []


def role_name(roles: list[dict], idx: int) -> str:
    if idx == TENTATIVE:
        return "Tentativo"
    if idx == ABSENT:
        return "Ausente"
    return roles[idx]["name"] if 0 <= idx < len(roles) else "?"


class EventButton(discord.ui.DynamicItem[discord.ui.Button], template=r"ev:(?P<eid>\d+):(?P<act>\d+|t|a|x|h)"):
    """Botón persistente: el evento y la acción van en el custom_id, así sobrevive a reinicios."""

    def __init__(self, eid: int, act: str, label: str = "", emoji: str | None = None,
                 style: discord.ButtonStyle = discord.ButtonStyle.secondary, disabled: bool = False):
        super().__init__(discord.ui.Button(
            label=label[:80] or None, emoji=emoji or None, style=style, disabled=disabled,
            custom_id=f"ev:{eid}:{act}",
        ))
        self.eid, self.act = eid, act

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["eid"]), match["act"])

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("Events").click(interaction, self.eid, self.act)


class WebButton(discord.ui.DynamicItem[discord.ui.Button], template=r"web:open"):
    """Botón fijo del canal de la web: da a quien lo pulsa su enlace personal (como /eventos)."""

    def __init__(self):
        super().__init__(discord.ui.Button(label="Entrar a la web", emoji="🌐", style=discord.ButtonStyle.primary,
                                           custom_id="web:open"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def callback(self, interaction: discord.Interaction):
        await interaction.client.get_cog("Events").send_link(interaction)


def build_view(ev: dict) -> discord.ui.View | None:
    view = discord.ui.View(timeout=None)
    if ev["status"] == "cancelled":  # solo cambiar la hora (si es futura, vuelve a abrirse)
        view.add_item(EventButton(ev["id"], "h", "Cambiar hora", "🕒", discord.ButtonStyle.primary))
        return view
    disabled = ev["status"] != "open"
    roles = json.loads(ev["roles"])[:MAX_ROLES]
    per_row = balanced_cols(len(roles), 5)
    for idx, role in enumerate(roles):
        btn = EventButton(ev["id"], str(idx), role["name"], role["emoji"] or None, disabled=disabled)
        btn.item.row = idx // per_row
        view.add_item(btn)
    extra = (("t", "Tentativo", "❓", discord.ButtonStyle.secondary),
             ("a", "Ausente", "🚫", discord.ButtonStyle.secondary),
             ("x", "Desapuntarme", "✖️", discord.ButtonStyle.danger),
             ("h", "Cambiar hora", "🕒", discord.ButtonStyle.primary))  # solo creador u organizador
    for act, label, emoji, style in extra:
        btn = EventButton(ev["id"], act, label, emoji, style, disabled=disabled and act != "h")  # la hora siempre
        btn.item.row = 4
        view.add_item(btn)
    return view


def apply_slots(roles_json: str, slots: list | None) -> str:
    """Plazas elegidas al crear el evento: [{"name", "max"}] en el orden de la plantilla; los que faltan no van."""
    if slots is None:
        return roles_json
    roles = {r["name"].lower(): r for r in json.loads(roles_json)}
    out = []
    for s in slots:
        r = roles.pop(str((s or {}).get("name") or "").lower(), None) if isinstance(s, dict) else None
        if r is None:
            raise EventError("Uno de los roles no es de la plantilla. Recarga la página.")
        try:
            limit = int(s.get("max") or 0)
        except (TypeError, ValueError):
            raise EventError(f"Plazas de {r['name']}: tiene que ser un número.")
        if not 0 <= limit <= 99:
            raise EventError(f"Plazas de {r['name']}: entre 0 (sin límite) y 99.")
        out.append({**r, "max": limit})
    if not out:
        raise EventError("El evento necesita al menos un rol.")
    return json.dumps(out, ensure_ascii=False)


# Objetos y habilidades de Albion (los genera tools/albion_data.py) para describir las builds en Discord.
_ALBION: dict | None = None
SLOT_NAMES = (("mainhand", "Arma"), ("offhand", "Secundaria"), ("head", "Casco"), ("armor", "Pecho"),
              ("shoes", "Botas"), ("cape", "Capa"), ("bag", "Bolsa"), ("potion", "Poción"), ("food", "Comida"),
              ("mount", "Montura"))
SPELL_LABELS = (("q", "Q"), ("w", "W"), ("e", "E"), ("a", "Activa"), ("p", "Pasiva"), ("p2", "Pasiva 2"))


def albion() -> dict:
    global _ALBION
    if _ALBION is None:
        try:
            data = json.loads((Path(__file__).resolve().parent.parent / "web_static" / "albion.json").read_text())
            _ALBION = {"items": {i["id"]: i for i in data["items"]}, "spells": data["spells"]}
        except (OSError, ValueError, KeyError):
            _ALBION = {"items": {}, "spells": {}}
    return _ALBION


def albion_item(item_id: str | None) -> dict | None:
    return albion()["items"].get(item_id) if item_id else None


def build_name(b) -> str:
    return b if isinstance(b, str) else str(b.get("name") or "")


def build_summary(b) -> str:
    """Texto de una build para Discord: cada objeto con sus habilidades."""
    if not isinstance(b, dict):
        return ""
    data, lines = albion(), []
    items, spells = b.get("items") or {}, b.get("spells") or {}
    for slot, label in SLOT_NAMES:
        item = albion_item(items.get(slot))
        if not item:
            continue
        chosen = spells.get(slot) or {}
        sp = " · ".join(f"{lab} {data['spells'].get(chosen[k], chosen[k])}" for k, lab in SPELL_LABELS if chosen.get(k))
        lines.append(f"**{label}:** {item['n']}" + (f" — {sp}" if sp else ""))
    if b.get("notes"):
        lines.append(f"📝 {b['notes']}")
    return "\n".join(lines)


class BuildPicker(discord.ui.View):
    """Menú privado para elegir la build al apuntarse en un rol que tiene builds."""

    def __init__(self, cog: "Events", eid: int, idx: int, builds: list, current: str | None):
        super().__init__(timeout=180)
        self.cog, self.eid, self.idx = cog, eid, idx
        options = []
        for n, b in enumerate(builds[:25], 1):
            name = build_name(b)
            weapon = albion_item((b.get("items") or {}).get("mainhand")) if isinstance(b, dict) else None
            armor = albion_item((b.get("items") or {}).get("armor")) if isinstance(b, dict) else None
            desc = " · ".join(x["n"] for x in (weapon, armor) if x)
            options.append(discord.SelectOption(label=f"{n}. {name}"[:100], value=name[:100], default=name == current,
                                                description=desc[:100] or None))
        select = discord.ui.Select(placeholder="Elige tu build", options=options)
        select.callback = self.chosen
        self.add_item(select)

    async def chosen(self, interaction: discord.Interaction):
        await self.cog.pick_build(interaction, self.eid, self.idx, interaction.data["values"][0])


def local_tz() -> ZoneInfo:
    return ZoneInfo(config.TIMEZONE)


class TimeModal(discord.ui.Modal, title="Cambiar la hora del evento"):
    """Ventana del botón «Cambiar hora». La hora se escribe en config.TIMEZONE (España)."""

    def __init__(self, cog: "Events", eid: int, start_ts: int):
        super().__init__(timeout=300)
        self.cog, self.eid = cog, eid
        current = datetime.fromtimestamp(start_ts, local_tz())
        self.day = discord.ui.TextInput(label="Día (DD/MM/AAAA)", default=current.strftime("%d/%m/%Y"),
                                        min_length=8, max_length=10)
        self.hour = discord.ui.TextInput(label="Hora (HH:MM, hora de España)", default=current.strftime("%H:%M"),
                                         min_length=3, max_length=5)
        self.add_item(self.day)
        self.add_item(self.hour)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            naive = datetime.strptime(f"{self.day.value.strip()} {self.hour.value.strip().replace('.', ':')}",
                                      "%d/%m/%Y %H:%M")
        except ValueError:
            await interaction.response.send_message(
                "No entendí la fecha. Usa el formato **DD/MM/AAAA** y **HH:MM**, por ejemplo 05/11/2026 y 21:30.",
                ephemeral=True)
            return
        ts = int(naive.replace(tzinfo=local_tz()).timestamp())
        if ts < time.time() - 60:
            await interaction.response.send_message("Esa hora ya ha pasado.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            member = interaction.user if isinstance(interaction.user, discord.Member) \
                else await self.cog.member(interaction.user.id)
            await self.cog.edit_event(member, self.eid, ts)
        except EventError as e:
            await interaction.followup.send(str(e), ephemeral=True)
            return
        await interaction.followup.send(f"✅ Hora cambiada: <t:{ts}:F> (<t:{ts}:R>).", ephemeral=True)


class EventError(Exception):
    """Error con mensaje para el usuario (se muestra tal cual en la web o en Discord)."""


class Events(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.db = bot.db
        self._locks: dict[int, asyncio.Lock] = {}
        self.web = WebServer(bot, self)
        self._tidy_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._overview_cache: dict[str, bytes] = {}
        self._cancel_keep: dict[int, float] = {}  # mensaje de evento cancelado → hasta cuándo se ve
        self._voice_grace: dict[int, float] = {}  # evento recuperado → hasta cuándo no se borra su voz por vacía

    async def cog_load(self):
        self.bot.add_dynamic_items(EventButton, WebButton)
        await self.web.start()
        self.tick.start()
        self.tidy_loop.start()
        asyncio.create_task(self.prewarm_weapons())

    async def cog_unload(self):
        self.tick.cancel()
        self.tidy_loop.cancel()
        self.bot.remove_dynamic_items(EventButton)
        await self.web.stop()

    def lock(self, eid: int) -> asyncio.Lock:
        return self._locks.setdefault(eid, asyncio.Lock())

    # ------------------------------------------------ permisos

    @property
    def guild(self) -> discord.Guild | None:
        return self.bot.get_guild(config.GUILD_ID) if config.GUILD_ID else (self.bot.guilds or [None])[0]

    async def member(self, user_id: int) -> discord.Member | None:
        guild = self.guild
        if not guild:
            return None
        m = guild.get_member(user_id)
        if m is None:
            try:
                m = await guild.fetch_member(user_id)
            except discord.HTTPException:
                return None
        return m

    @staticmethod
    def can_templates(member: discord.Member) -> bool:
        """Plantillas: SOLO el rol Organizador (ni siquiera los administradores sin ese rol)."""
        return bool(config.EVENTS_ROLE_ID and member.get_role(config.EVENTS_ROLE_ID))

    @staticmethod
    def can_use_channel(member: discord.Member, channel) -> bool:
        return bool(channel) and channel.permissions_for(member).view_channel

    @staticmethod
    def can_post_in(member: discord.Member, channel) -> bool:
        """Para publicar un evento hay que poder ver y escribir en el canal (p. ej. #anuncios solo GM)."""
        if not channel:
            return False
        if config.EVENT_CHANNEL_IDS and channel.id not in config.EVENT_CHANNEL_IDS:
            return False
        p = channel.permissions_for(member)
        return p.view_channel and p.send_messages

    def can_manage_event(self, member: discord.Member, ev: dict) -> bool:
        return ev["creator_id"] == member.id or self.can_templates(member)

    # ------------------------------------------------ render

    async def leader_name(self, ev: dict) -> str:
        m = await self.member(ev["creator_id"])
        return m.display_name if m else "?"

    async def weapon_emojis(self, families: set[str]) -> None:
        try:
            await asyncio.wait_for(weaponemoji.ensure(self.bot, families, albion()["items"]), timeout=30)
        except Exception as e:  # sin emoji sale el del rol: nunca debe impedir actualizar el anuncio
            log.warning("Emojis de armas: %r", e)

    async def prewarm_weapons(self) -> None:
        """Al arrancar, crea los emojis de todas las armas de las builds de los contenidos."""
        await self.bot.wait_until_ready()
        fams = set()
        for c in await self.db._all("SELECT roles FROM event_contents"):
            for r in json.loads(c["roles"] or "[]"):
                for b in r.get("builds") or []:
                    if isinstance(b, dict) and (b.get("items") or {}).get("mainhand"):
                        fams.add(b["items"]["mainhand"])
        await self.weapon_emojis(fams)
        for ev in await self.db.open_events():  # los anuncios abiertos pasan a mostrar las armas
            if any(s.get("build") for s in await self.db.signups(ev["id"])):
                try:
                    async with self.lock(ev["id"]):
                        await self.refresh_message(await self.db.get_event(ev["id"]))
                except Exception as e:
                    log.warning("No pude refrescar el evento %s: %r", ev["id"], e)

    async def render(self, ev: dict) -> tuple[discord.Embed, discord.ui.View | None]:
        signups = await self.db.signups(ev["id"])
        roles = json.loads(ev["roles"])
        fams = {build_mainhand(roles[s["role_idx"]], s.get("build")) for s in signups
                if 0 <= s["role_idx"] < len(roles) and s.get("build")}
        if any(f and not weaponemoji.get(f) for f in fams):
            await self.weapon_emojis({f for f in fams if f})
        return build_embed(ev, signups, await self.leader_name(ev)), build_view(ev)

    async def refresh_message(self, ev: dict) -> None:
        channel = self.bot.get_channel(ev["channel_id"])
        if not channel or not ev["message_id"]:
            return
        embed, view = await self.render(ev)
        msg = channel.get_partial_message(ev["message_id"])
        try:
            await retry(lambda: msg.edit(embed=embed, view=view), "actualizar el evento")
        except discord.NotFound:
            now = await self.db.get_event(ev["id"])
            if now and now["message_id"] != ev["message_id"]:
                return  # se volvió a publicar mientras tanto (orden de #content): nada que hacer
            if now and now["status"] != "open":
                await self.db.conn.execute("UPDATE events SET message_id = NULL WHERE id = ?", (ev["id"],))
                await self.db.conn.commit()  # cerrado y sin mensaje: sigue valiendo para el split
                return
            log.warning("El mensaje del evento %s ya no existe; lo marco como cancelado", ev["id"])
            await self.db.set_event_status(ev["id"], "cancelled")
        except (discord.HTTPException, *NET_ERRORS) as e:
            log.warning("No pude actualizar el evento %s: %s", ev["id"], e)

    # ------------------------------------------------ botones

    async def click(self, interaction: discord.Interaction, eid: int, act: str) -> None:
        if act == "h":
            await self.ask_new_time(interaction, eid)
            return
        async with self.lock(eid):
            ev = await self.db.get_event(eid)
            if not ev or ev["status"] != "open":
                await interaction.response.send_message("Las inscripciones de este evento están cerradas.",
                                                        ephemeral=True)
                return
            roles = json.loads(ev["roles"])
            user = interaction.user
            current = next((s for s in await self.db.signups(eid) if s["user_id"] == user.id), None)

            if act == "x":
                if not current:
                    await interaction.response.send_message("No estabas apuntado.", ephemeral=True)
                    return
                await self.db.remove_signup(eid, user.id)
                await self.db.log_signup(eid, user.id, user.name, user.display_name, "leave", None, None)
            else:
                idx = {"t": TENTATIVE, "a": ABSENT}.get(act)
                if idx is None:
                    idx = int(act)
                    if idx >= len(roles):
                        await interaction.response.send_message("Ese rol ya no existe.", ephemeral=True)
                        return
                if current and current["role_idx"] == idx and idx < 0:
                    name = "Tentativo" if idx == TENTATIVE else "Ausente"
                    await interaction.response.send_message(f"Ya estás apuntado como **{name}**.", ephemeral=True)
                    return
                builds = roles[idx].get("builds") if idx >= 0 else None
                if builds:  # primero se elige la build; el apuntado se hace al elegirla
                    if not (current and current["role_idx"] == idx) and await self.role_full(eid, roles, idx):
                        await interaction.response.send_message(
                            f"**{roles[idx]['name']}** está completo. Elige otro rol o apúntate como Tentativo.",
                            ephemeral=True)
                        return
                    await interaction.response.send_message(
                        f"¿Qué build llevas de **{roles[idx]['name']}**? Mira la imagen y elige por el número.",
                        view=BuildPicker(self, eid, idx, builds, current["build"] if current else None),
                        ephemeral=True)
                    await self.send_builds_overview(interaction, builds, roles[idx]["name"])
                    return
                if current and current["role_idx"] == idx:
                    await interaction.response.send_message(f"Ya estás apuntado como **{roles[idx]['name']}**.",
                                                            ephemeral=True)
                    return
                if idx >= 0 and await self.role_full(eid, roles, idx):
                    await interaction.response.send_message(
                        f"**{roles[idx]['name']}** está completo. Elige otro rol o apúntate como Tentativo.",
                        ephemeral=True)
                    return
                await self.db.set_signup(eid, user.id, idx, user.display_name)
                await self.db.log_signup(eid, user.id, user.name, user.display_name,
                                         "change" if current else "join", idx, role_name(roles, idx))

            embed, view = await self.render(ev)
            await interaction.response.edit_message(embed=embed, view=view)
            await self.sync_voice(ev)

    async def role_full(self, eid: int, roles: list[dict], idx: int) -> bool:
        limit = roles[idx]["max"]
        return bool(limit) and sum(1 for s in await self.db.signups(eid) if s["role_idx"] == idx) >= limit

    async def pick_build(self, interaction: discord.Interaction, eid: int, idx: int, build: str) -> None:
        """Segundo paso de apuntarse en un rol con builds: guarda rol + build y repinta el evento."""
        async with self.lock(eid):
            ev = await self.db.get_event(eid)
            if not ev or ev["status"] != "open":
                await interaction.response.edit_message(content="Las inscripciones de este evento están cerradas.",
                                                        view=None)
                return
            roles = json.loads(ev["roles"])
            chosen = next((b for b in roles[idx].get("builds") or [] if build_name(b) == build), None) \
                if idx < len(roles) else None
            if chosen is None:
                await interaction.response.edit_message(content="Ese rol o esa build ya no existen.", view=None)
                return
            user = interaction.user
            current = next((s for s in await self.db.signups(eid) if s["user_id"] == user.id), None)
            same_role = bool(current) and current["role_idx"] == idx
            if not same_role and await self.role_full(eid, roles, idx):
                await interaction.response.edit_message(
                    content=f"**{roles[idx]['name']}** se acaba de llenar. Elige otro rol o apúntate como Tentativo.",
                    view=None)
                return
            await self.db.set_signup(eid, user.id, idx, user.display_name, build)
            await self.db.log_signup(eid, user.id, user.name, user.display_name,
                                     "change" if current else "join", idx, role_name(roles, idx), build)
            await interaction.response.edit_message(
                content=f"✅ Apuntado como **{roles[idx]['name']}** con **{build}**.", view=None)
            await self.refresh_message(ev)
            await self.sync_voice(ev)
        await self.send_build_image(interaction, chosen, f"{roles[idx]['name']} · {ev['title']}")

    async def send_builds_overview(self, interaction: discord.Interaction, builds: list, role: str) -> None:
        """Al elegir build: una imagen con todas las builds del rol, numeradas como en el menú."""
        shown = [b for b in builds[:25] if isinstance(b, dict) and b.get("items")]
        if not shown:
            return
        try:
            from bot import buildimg
            data = albion()
            key = buildimg.cache_key({"many": builds[:25]}, role)
            png = self._overview_cache.get(key)
            if png is None:
                png = await buildimg.render_many([b if isinstance(b, dict) else {"name": str(b)} for b in builds[:25]],
                                                 data["items"],
                                                 data["spells"], f"Builds de {role}")
                if len(self._overview_cache) > 50:
                    self._overview_cache.clear()
                self._overview_cache[key] = png
            await interaction.edit_original_response(
                attachments=[discord.File(io.BytesIO(png), filename="builds.png")])
        except Exception:
            log.exception("No pude hacer la imagen de las builds de %s", role)

    async def send_build_image(self, interaction: discord.Interaction, build, subtitle: str) -> None:
        """Añade a la respuesta la imagen de la build (rejilla de equipo + habilidades). Si falla, el texto."""
        if not isinstance(build, dict) or not (build.get("items") or build.get("notes")):
            return
        try:
            from bot import buildimg
            data = albion()
            png = await buildimg.render(build, data["items"], data["spells"], subtitle)
            await interaction.edit_original_response(
                attachments=[discord.File(io.BytesIO(png), filename="build.png")])
        except Exception:
            log.exception("No pude hacer la imagen de la build %s", build.get("name"))
            try:
                await interaction.edit_original_response(
                    content=f"{(await interaction.original_response()).content}\n\n{build_summary(build)}"[:2000])
            except discord.HTTPException:
                pass

    # ------------------------------------------------ acciones (las usa la web)

    async def publish(self, member: discord.Member, template_id: int, channel_id: int, start_ts: int,
                      slots: list | None = None) -> dict:
        """Crea el evento con la plantilla. Quien lo crea elige canal, día, hora y cuántos de cada rol (slots)."""
        guild = self.guild
        tpl = await self.db.get_template(guild.id, template_id)
        if not tpl:
            raise EventError("Esa plantilla ya no existe.")
        channel = guild.get_channel(channel_id)
        if not channel or channel.type not in (discord.ChannelType.text, discord.ChannelType.news):
            raise EventError("Elige un canal de texto.")
        if not self.can_post_in(member, channel):
            raise EventError(f"No puedes escribir en #{channel.name}, así que no puedes publicar ahí.")
        if start_ts < time.time() - 60:
            raise EventError("La fecha del evento ya ha pasado.")
        eid = await self.db.create_event({
            "guild_id": guild.id, "template_id": tpl["id"], "title": tpl["title"], "description": tpl["description"],
            "channel_id": channel.id, "creator_id": member.id, "start_ts": start_ts,
            "mention": tpl["mention"], "roles": apply_slots(await self.event_roles(tpl), slots), "color": tpl["color"],
            "image_url": tpl["image_url"], "extras": "[]",
        })
        ev = await self.db.get_event(eid)
        embed, view = await self.render(ev)
        content = mention_text(config.EVENT_MENTION_ROLE_IDS)  # siempre avisa a los mismos roles
        # con el candado de tidy: si no, una limpieza a la vez ve el mensaje nuevo sin su id guardado y lo borra
        async with self._tidy_lock:
            msg = await self._send_event(eid, ev, channel, content, embed, view)
        log.info("Evento %s publicado por %s en #%s", eid, member, channel.name)
        self.tidy_soon()
        return {"id": eid, "url": msg.jump_url}

    async def _send_event(self, eid, ev, channel, content, embed, view):
        try:
            msg = await channel.send(
                content=content, embed=embed, view=view, files=image_files(ev),
                allowed_mentions=discord.AllowedMentions(
                    everyone=False, users=False, roles=[discord.Object(r) for r in config.EVENT_MENTION_ROLE_IDS]),
            )
        except (discord.HTTPException, *NET_ERRORS) as e:
            await self.db.delete_event(eid)
            log.warning("No pude publicar el evento %s: %s", eid, e)
            raise EventError("Discord rechazó el mensaje. Revisa los emojis y la imagen de la plantilla.") from e
        await self.db.set_event_message(eid, msg.id)
        return msg

    async def event_roles(self, tpl: dict) -> str:
        """Roles del evento: los de la plantilla con las builds (y el emoji) actuales de su contenido."""
        roles = json.loads(tpl["roles"])
        content = tpl.get("content_id") and await self.db.get_content(tpl["guild_id"], tpl["content_id"])
        if content:
            by_name = {r["name"].lower(): r for r in json.loads(content["roles"])}
            for r in roles:
                src = by_name.get(r["name"].lower())
                if src:
                    r["emoji"] = src["emoji"] or r["emoji"]
                    if src.get("builds"):
                        r["builds"] = src["builds"][:25]
        return json.dumps(roles, ensure_ascii=False)

    async def sync_content(self, guild_id: int, content_id: int) -> int:
        """Lleva a los eventos abiertos de ese contenido sus builds y emojis actuales (se llama al guardar en la web).
        Respeta los roles y las plazas que se eligieron al crear cada evento."""
        content = await self.db.get_content(guild_id, content_id)
        if not content:
            return 0
        by_name = {r["name"].lower(): r for r in json.loads(content["roles"])}
        events = await self.db._all(
            "SELECT e.id FROM events e JOIN event_templates t ON t.id = e.template_id "
            "WHERE e.status = 'open' AND t.content_id = ?", (content_id,))
        changed = 0
        for row in events:
            async with self.lock(row["id"]):
                ev = await self.db.get_event(row["id"])
                if not ev or ev["status"] != "open":
                    continue
                roles = json.loads(ev["roles"])
                emojis_before = [r.get("emoji") for r in roles]
                for r in roles:
                    src = by_name.get(r["name"].lower())
                    if not src:
                        continue
                    r["emoji"] = src["emoji"] or r["emoji"]
                    if src.get("builds"):
                        r["builds"] = src["builds"][:25]
                    else:
                        r.pop("builds", None)
                new = json.dumps(roles, ensure_ascii=False)
                if new == ev["roles"]:
                    continue
                await self.db.conn.execute("UPDATE events SET roles = ? WHERE id = ?", (new, ev["id"]))
                await self.db.conn.commit()
                changed += 1
                if emojis_before != [r.get("emoji") for r in roles]:  # el mensaje solo cambia si cambian los emojis
                    await self.refresh_message(await self.db.get_event(ev["id"]))
        if changed:
            log.info("Contenido %s: %d evento(s) abiertos actualizados", content_id, changed)
        return changed

    async def edit_event(self, member: discord.Member, eid: int, start_ts: int, title: str | None = None,
                         description: str | None = None, slots: list | None = None) -> None:
        """Cambiar un evento publicado: fecha, título, descripción y plazas de cada rol (se pueden añadir roles de su
        plantilla o quitar los que no tengan a nadie). Los apuntados se quedan en su rol aunque cambie el orden."""
        async with self.lock(eid):
            ev = await self.db.get_event(eid)
            if not ev or ev["guild_id"] != self.guild.id:
                raise EventError("Ese evento no existe.")
            if not self.can_manage_event(member, ev):
                raise EventError("Solo quien creó el evento o un organizador pueden editarlo.")
            # también si ya empezó o se canceló: con una hora futura vuelve a estar abierto en #content
            was = ev["status"]
            if was == "closed" and start_ts > time.time() and await self.db._one(
                    "SELECT 1 FROM event_splits WHERE event_id = ? AND status != 'undone'", (eid,)):
                raise EventError("Ese evento ya tiene un reparto hecho: deshazlo antes de cambiarle la hora.")
            roles_json, moves = ev["roles"], {}
            if slots is not None:
                roles_json, moves = await self._edit_roles(ev, slots)
            moved = start_ts != ev["start_ts"]
            await self.db.conn.execute(
                "UPDATE events SET start_ts = ?, title = ?, description = ?, roles = ?, "
                "reminded = CASE WHEN ? THEN 0 ELSE reminded END, "
                "status = CASE WHEN ? > ? THEN 'open' ELSE status END WHERE id = ?",
                (start_ts, title if title is not None else ev["title"],
                 description if description is not None else ev["description"], roles_json,
                 moved, start_ts, int(time.time()), eid),
            )
            for uid, idx in moves.items():
                await self.db.conn.execute("UPDATE event_signups SET role_idx = ? WHERE event_id = ? AND user_id = ?",
                                           (idx, eid, uid))
            await self.db.conn.commit()
            ev = await self.db.get_event(eid)
            reopened = was != "open" and ev["status"] == "open"
            if reopened and ev["message_id"]:
                self._cancel_keep.pop(ev["message_id"], None)
            if not reopened:
                await self.refresh_message(ev)
            if ev.get("voice_channel_id"):
                await self.sync_voice(ev)
            log.info("Evento %s editado por %s%s", eid, member, f" (reabierto, antes {was})" if reopened else "")
        if reopened:  # se vuelve a publicar (sin avisar): el mensaje cancelado/cerrado puede estar ya borrado
            channel = self.bot.get_channel(ev["channel_id"])
            if channel:
                async with self._tidy_lock:
                    await self.repost(channel, eid)
        self.tidy_soon()

    async def _edit_roles(self, ev: dict, slots: list) -> tuple[str, dict]:
        """Nuevos roles del evento y a qué índice pasa cada apuntado {user_id: idx}."""
        old = json.loads(ev["roles"])
        pool = json.dumps(old, ensure_ascii=False)
        tpl = ev.get("template_id") and await self.db.get_template(ev["guild_id"], ev["template_id"])
        if tpl:  # roles de la plantilla que el evento no lleva: se pueden añadir
            have = {r["name"].lower() for r in old}
            pool = json.dumps(old + [r for r in json.loads(await self.event_roles(tpl)) if r["name"].lower() not in have],
                              ensure_ascii=False)
        new = json.loads(apply_slots(pool, slots))
        new_idx = {r["name"].lower(): i for i, r in enumerate(new)}
        moves, count = {}, {}
        for s in await self.db.signups(ev["id"]):
            if s["role_idx"] < 0:
                continue
            name = old[s["role_idx"]]["name"] if s["role_idx"] < len(old) else "?"
            if name.lower() not in new_idx:
                n = sum(1 for x in await self.db.signups(ev["id"]) if x["role_idx"] == s["role_idx"])
                raise EventError(f"En {name} hay {n} apuntado(s): no se puede quitar ese rol.")
            idx = new_idx[name.lower()]
            count[idx] = count.get(idx, 0) + 1
            if idx != s["role_idx"]:
                moves[s["user_id"]] = idx
        for idx, n in count.items():
            if new[idx]["max"] and n > new[idx]["max"]:
                raise EventError(f"En {new[idx]['name']} ya hay {n} apuntados: pon al menos {n} plazas (o 0 = sin límite).")
        return json.dumps(new, ensure_ascii=False), moves

    async def cancel_event(self, member: discord.Member, eid: int) -> None:
        async with self.lock(eid):
            ev = await self.db.get_event(eid)
            if not ev or ev["guild_id"] != self.guild.id:
                raise EventError("Ese evento no existe.")
            if not self.can_manage_event(member, ev):
                raise EventError("Solo quien creó el evento o un organizador pueden cancelarlo.")
            await self.db.set_event_status(eid, "cancelled")
            ev = await self.db.get_event(eid)
            await self.refresh_message(ev)
            self.keep_cancelled(ev)
            log.info("Evento %s cancelado por %s", eid, member)
        self.tidy_soon(CANCELLED_GRACE + 2)

    async def restore_event(self, member: discord.Member, eid: int, done: bool = True) -> str:
        """Deshace una cancelación. done=True («sí se hizo»): queda como hecho (cerrado, con su lista final, listo
        para el split). done=False («reactivar», solo si aún no ha empezado): vuelve a estar abierto en #content."""
        async with self.lock(eid):
            ev = await self.db.get_event(eid)
            if not ev or ev["guild_id"] != self.guild.id:
                raise EventError("Ese evento no existe.")
            if ev["status"] != "cancelled":
                raise EventError("Ese evento no está cancelado.")
            started = done
            if not done and time.time() >= ev["start_ts"]:
                raise EventError("Ya ha pasado su hora: si se hizo, recupéralo como hecho.")
            await self.db.set_event_status(eid, "closed" if started else "open")
            ev = await self.db.get_event(eid)
            now = time.time()
            recent = started and (now < ev["start_ts"] + CLOSED_GRACE  # se está haciendo ahora: vuelve a #content
                                  or now < (ev.get("keep_msg_until") or 0))
            if started:
                await self.save_roster(ev)
                if not recent:
                    await self.refresh_message(ev)
                if now < ev["start_ts"] + VOICE_MAX_AGE:  # su canal de voz otra vez (lo borró la cancelación)
                    self._voice_grace[eid] = now + VOICE_EMPTY_AFTER
                    await self.sync_voice(ev, create=True)
        if recent:
            async with self._tidy_lock:
                await self.repost_closed(ev)
        if not started:
            channel = self.bot.get_channel(ev["channel_id"])
            if channel:  # se vuelve a publicar (sin avisar): el mensaje cancelado puede estar ya borrado
                async with self._tidy_lock:
                    await self.repost(channel, eid)
        log.info("Evento %s recuperado por %s (%s)", eid, member, "hecho" if started else "abierto")
        self.tidy_soon()
        return "closed" if started else "open"

    # ------------------------------------------------ #content limpio y ordenado

    def keep_cancelled(self, ev: dict | None) -> None:
        """El mensaje de un evento recién cancelado se ve un momento (con su aviso) y luego se borra."""
        if ev and ev.get("message_id"):
            self._cancel_keep[ev["message_id"]] = time.time() + CANCELLED_GRACE

    def tidy_soon(self, delay: float = 0) -> None:
        async def run():
            if delay:
                await asyncio.sleep(delay)
            await self.tidy()
        task = asyncio.create_task(run())
        self._tasks.add(task)  # guardar referencia: si no, la tarea puede desaparecer a medias
        task.add_done_callback(self._tasks.discard)

    @tasks.loop(minutes=5)
    async def tidy_loop(self):
        await self.tidy()

    @tidy_loop.before_loop
    async def before_tidy(self):
        await self.bot.wait_until_ready()

    async def tidy(self) -> None:
        """En #content solo quedan los eventos abiertos (y lo fijado), con el que empieza antes abajo del todo.
        Lo demás se borra. Discord no deja mover mensajes: para ordenar, se vuelven a publicar (sin avisar)."""
        channel = self.bot.get_channel(config.CONTENT_CHANNEL_ID)
        if not channel:
            return
        async with self._tidy_lock:
            try:
                evs = [e for e in await self.db.open_events() if e["channel_id"] == channel.id]
                keep = {e["message_id"] for e in evs}
                # las que acaban de empezar se quedan unos minutos más (ya cerradas) antes de borrarse
                recent_closed = await self.db._all(
                    "SELECT message_id FROM events WHERE status = 'closed' AND message_id IS NOT NULL "
                    "AND channel_id = ? AND (start_ts > ? OR keep_msg_until > ?)",
                    (channel.id, int(time.time()) - CLOSED_GRACE, int(time.time())))  # keep_msg_until: a mano
                keep |= {e["message_id"] for e in recent_closed}
                now = time.time()  # las canceladas, solo un momento
                self._cancel_keep = {m: t for m, t in self._cancel_keep.items() if t > now}
                keep |= set(self._cancel_keep)
                junk = [m async for m in channel.history(limit=None) if m.id not in keep and not m.pinned
                        and not (m.reference and m.reference.message_id in keep)]  # avisos en respuesta al evento
                if junk:
                    ids = [m.id for m in junk]
                    for i in range(0, len(ids), 500):  # los eventos cerrados se quedan sin mensaje (no se cancelan)
                        part = ids[i:i + 500]
                        await self.db.conn.execute(f"UPDATE events SET message_id = NULL WHERE status != 'open' AND "
                                                   f"message_id IN ({','.join('?' * len(part))})", part)
                    await self.db.conn.commit()
                    cutoff = discord.utils.utcnow() - timedelta(days=13, hours=12)
                    recent = [m for m in junk if m.created_at > cutoff]
                    for i in range(0, len(recent), 100):
                        await channel.delete_messages(recent[i:i + 100])
                    for m in junk:
                        if m.created_at <= cutoff:  # más de 14 días: Discord obliga a borrarlos uno a uno
                            try:
                                await m.delete()
                            except discord.NotFound:
                                pass
                    log.info("#%s: %d mensajes borrados", channel.name, len(junk))
                current = sorted(evs, key=lambda e: e["message_id"])
                wanted = sorted(evs, key=lambda e: (-e["start_ts"], e["id"]))
                i = 0
                while i < len(current) and current[i]["id"] == wanted[i]["id"]:
                    i += 1
                for ev in wanted[i:]:
                    await self.repost(channel, ev["id"])
            except (discord.HTTPException, *NET_ERRORS) as e:
                log.warning("No pude ordenar #%s: %s", channel.name, e)
            except Exception:
                log.exception("Fallo ordenando #%s", channel.name)

    async def repost_closed(self, ev: dict) -> None:
        """Vuelve a poner en su canal una actividad recuperada como hecha (ya empezada), sin avisar a nadie."""
        channel = self.bot.get_channel(ev["channel_id"])
        if not channel:
            return
        async with self.lock(ev["id"]):
            ev = await self.db.get_event(ev["id"])
            embed, view = await self.render(ev)
            try:
                msg = await channel.send(content=mention_text(config.EVENT_MENTION_ROLE_IDS), embed=embed, view=view,
                                         files=image_files(ev), allowed_mentions=discord.AllowedMentions.none(),
                                         silent=True)
            except (discord.HTTPException, *NET_ERRORS) as e:
                log.warning("No pude volver a publicar el evento %s: %s", ev["id"], e)
                return
            await self.db.set_event_message(ev["id"], msg.id)
            if ev["message_id"]:
                self._cancel_keep.pop(ev["message_id"], None)
                try:
                    await channel.get_partial_message(ev["message_id"]).delete()
                except discord.HTTPException:
                    pass

    async def repost(self, channel, eid: int) -> None:
        async with self.lock(eid):
            ev = await self.db.get_event(eid)
            if not ev or ev["status"] != "open":
                return
            embed, view = await self.render(ev)
            msg = await channel.send(content=mention_text(config.EVENT_MENTION_ROLE_IDS), embed=embed, view=view,
                                     files=image_files(ev), allowed_mentions=discord.AllowedMentions.none(), silent=True)  # ya se avisó al publicar
            await self.db.set_event_message(eid, msg.id)
            if ev["message_id"]:
                try:
                    await channel.get_partial_message(ev["message_id"]).delete()
                except discord.HTTPException:
                    pass

    # ------------------------------------------------ recordatorio y cierre

    @tasks.loop(seconds=30)
    async def tick(self):
        now = int(time.time())
        if self.tick.current_loop == 0:  # al arrancar: repintar con el diseño actual (tras un despliegue)
            for ev in await self.db.recent_events(now - 24 * 3600):
                if ev["status"] == "open" and now >= ev["start_ts"]:
                    continue  # lo repinta el cierre de abajo; dos ediciones seguidas a veces solo aplicaban una
                async with self.lock(ev["id"]):
                    await self.refresh_message(ev)
        if self.guild:
            try:
                await self.cleanup_voice(now)
            except Exception:
                log.exception("Fallo revisando los canales de voz de eventos")
        for ev in await self.db.open_events():
            try:
                if not ev["reminded"] and now >= ev["start_ts"] - config.REMIND_MINUTES * 60:
                    await self.db.mark_reminded(ev["id"])
                    if now < ev["start_ts"] + 300:  # no avisar de eventos que ya pasaron (bot apagado)
                        await self.remind(ev)
                if now >= ev["start_ts"]:
                    async with self.lock(ev["id"]):
                        ev = await self.db.get_event(ev["id"])
                        if not ev or ev["status"] != "open":
                            continue
                        missing = missing_slots(ev, await self.db.signups(ev["id"]))
                        if missing:  # no se llenó: se cancela en vez de empezar
                            await self.db.set_event_status(ev["id"], "cancelled")
                            ev = await self.db.get_event(ev["id"])
                            await self.refresh_message(ev)
                            self.keep_cancelled(ev)
                            await self.announce_unfilled(ev, missing)
                            self.tidy_soon(CANCELLED_GRACE + 2)
                            continue
                        await self.db.set_event_status(ev["id"], "closed")
                        await self.save_roster(ev)
                        await self.refresh_message(await self.db.get_event(ev["id"]))
                    self.tidy_soon(max(0, ev["start_ts"] + CLOSED_GRACE - now) + 5)  # fuera de #content a las 2 h
            except Exception:
                log.exception("Fallo procesando el evento %s", ev["id"])

    @tick.before_loop
    async def before_tick(self):
        await self.bot.wait_until_ready()

    async def save_roster(self, ev: dict) -> None:
        """Foto final de los apuntados al empezar el evento, para usarla desde otros bots."""
        roles = json.loads(ev["roles"])
        guild = self.guild
        rows, pos = [], 0
        for s in await self.db.signups(ev["id"]):
            if s["role_idx"] >= 0:
                pos += 1
            member = guild.get_member(s["user_id"]) if guild else None
            rows.append({
                "user_id": s["user_id"], "username": member.name if member else "", "name": s["name"],
                "role_idx": s["role_idx"], "role_name": role_name(roles, s["role_idx"]),
                "position": pos if s["role_idx"] >= 0 else None, "signed_at": s["signed_at"],
                "build": s.get("build") if s["role_idx"] >= 0 else None,
            })
        await self.db.save_roster(ev["id"], rows)
        log.info("Lista final del evento %s guardada (%d apuntados)", ev["id"], pos)

    async def ask_new_time(self, interaction: discord.Interaction, eid: int) -> None:
        ev = await self.db.get_event(eid)
        if not ev:
            await interaction.response.send_message("Este evento ya no existe.", ephemeral=True)
            return
        member = interaction.user if isinstance(interaction.user, discord.Member) else await self.member(interaction.user.id)
        if not member or not self.can_manage_event(member, ev):
            await interaction.response.send_message(
                "Solo quien creó el evento (o un Organizador) puede cambiar la hora.", ephemeral=True)
            return
        await interaction.response.send_modal(TimeModal(self, eid, ev["start_ts"]))

    async def announce_unfilled(self, ev: dict, missing: list[tuple[dict, int]]) -> None:
        """Aviso de que la actividad se cancela por no llenarse, mencionando a los apuntados."""
        log.info("Evento %s cancelado: no se llenó (faltan %s)", ev["id"], missing_text(missing))
        channel = self.bot.get_channel(ev["channel_id"])
        users = [s["user_id"] for s in await self.db.signups(ev["id"]) if s["role_idx"] >= 0]
        if not channel:
            return
        text = (f"❌ **{ev['title']}** se cancela porque no se ha llenado (faltaban: {missing_text(missing)})."
                + ("\n" + " ".join(f"<@{u}>" for u in users) if users else ""))
        try:
            await retry(lambda: channel.send(text[:2000], allowed_mentions=discord.AllowedMentions(users=True)),
                        "avisar de la cancelación")
        except (discord.HTTPException, *NET_ERRORS) as e:
            log.warning("No pude avisar de la cancelación del evento %s: %s", ev["id"], e)

    async def remind(self, ev: dict) -> None:
        """Aviso antes de empezar: por MD a cada apuntado (nadie más lo ve). A quien tenga los MD cerrados se le
        menciona en una respuesta al anuncio, que es la única forma de que le llegue."""
        channel = self.bot.get_channel(ev["channel_id"])
        signups = await self.db.signups(ev["id"])
        users = list(dict.fromkeys(s["user_id"] for s in signups if s["role_idx"] >= 0))
        if not channel or not users:
            return
        voice = await self.sync_voice(ev, create=True)
        missing = missing_slots(ev, signups)
        link = f"https://discord.com/channels/{channel.guild.id}/{channel.id}/{ev['message_id']}" \
            if ev.get("message_id") else None
        text = f"⏰ **{ev['title']}** empieza <t:{ev['start_ts']}:R> (<t:{ev['start_ts']}:t>)." \
               + (f"\n🔊 Canal de voz: {voice.mention}" if voice else "") \
               + (f"\n⚠️ Faltan: {missing_text(missing)}. Si no se llena antes de empezar, **se cancela**." if missing else "") \
               + (f"\n{link}" if link else "")
        failed = []
        for uid in users:
            member = channel.guild.get_member(uid)
            try:
                member = member or await channel.guild.fetch_member(uid)
                await member.send(text[:2000])
            except (discord.HTTPException, *NET_ERRORS):
                failed.append(uid)
        log.info("Aviso del evento %s por MD: %d de %d", ev["id"], len(users) - len(failed), len(users))
        if not failed:
            return
        ref = discord.MessageReference(message_id=ev["message_id"], channel_id=channel.id, fail_if_not_exists=False)
        fallback = text + "\nCon los MD cerrados: " + " ".join(f"<@{u}>" for u in failed)
        try:
            await retry(lambda: channel.send(fallback[:2000], reference=ref,
                                             allowed_mentions=discord.AllowedMentions(users=True)),
                        "avisar del evento")
        except (discord.HTTPException, *NET_ERRORS) as e:
            log.warning("No pude avisar del evento %s: %s", ev["id"], e)

    # ------------------------------------------------ canal de voz de la actividad

    async def sync_voice(self, ev: dict, create: bool = False) -> discord.VoiceChannel | None:
        """Canal de voz de la actividad: lo ven MIEMBRO, contenido y cooldown, pero solo entran los apuntados (y el
        creador), con tantas plazas como apuntados.
        create=True lo crea si no existe (al avisar); si no, solo actualiza el que haya."""
        guild = self.guild
        if not guild:
            return None
        voice = guild.get_channel(ev.get("voice_channel_id") or 0)
        if not voice and not create:
            return None
        users = [s["user_id"] for s in await self.db.signups(ev["id"]) if s["role_idx"] >= 0]
        allowed = {uid: guild.get_member(uid) for uid in dict.fromkeys(users + [ev["creator_id"]])}
        allow = discord.PermissionOverwrite(view_channel=True, connect=True, speak=True, use_voice_activation=True,
                                            stream=True)
        overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False, connect=False),
                      guild.me: discord.PermissionOverwrite(view_channel=True, connect=True, manage_channels=True)}
        for role_id in config.EVENT_VOICE_VIEW_ROLE_IDS:  # lo ven todos (y quién está dentro); entran solo los apuntados
            role = guild.get_role(role_id)
            if role:
                overwrites[role] = discord.PermissionOverwrite(view_channel=True, connect=False)
        overwrites.update({m: allow for m in allowed.values() if m})
        for bot_id in config.MUSIC_BOT_IDS:  # el bot de música puede entrar (no cuenta para las plazas)
            music = guild.get_member(bot_id)
            if music:
                overwrites[music] = allow
        limit = max(1, min(99, len(allowed) + sum(1 for b in config.MUSIC_BOT_IDS if guild.get_member(b))))
        # apuntados + el creador (si no está apuntado) + el bot de música
        try:
            if voice:
                if voice.user_limit != limit or voice.overwrites != overwrites:
                    await voice.edit(user_limit=limit, overwrites=overwrites, reason=f"Apuntados del evento #{ev['id']}")
                return voice
            category = guild.get_channel(config.EVENT_VOICE_CATEGORY_ID)
            voice = await guild.create_voice_channel(
                f"🎯 {ev['title']}"[:100], category=category if isinstance(category, discord.CategoryChannel) else None,
                user_limit=limit, overwrites=overwrites, reason=f"Canal de voz del evento #{ev['id']}")
            await self.db.conn.execute("UPDATE events SET voice_channel_id = ? WHERE id = ?", (voice.id, ev["id"]))
            await self.db.conn.commit()
            log.info("Canal de voz %s creado para el evento %s (%d plazas)", voice.id, ev["id"], limit)
            return voice
        except (discord.HTTPException, *NET_ERRORS) as e:
            log.warning("No pude preparar el canal de voz del evento %s: %s", ev["id"], e)
            return voice

    async def cleanup_voice(self, now: int) -> None:
        """Borra los canales de voz de actividades ya empezadas cuando se quedan vacíos (o a las 12 h), también si se
        cancelaron: cancelar no borra el canal."""
        rows = await self.db._all("SELECT id, start_ts, status, voice_channel_id, keep_voice FROM events "
                                  "WHERE voice_channel_id IS NOT NULL")
        for ev in rows:
            voice = self.guild.get_channel(ev["voice_channel_id"]) if self.guild else None
            gone = voice is None
            # cancelada o no, sigue las mismas reglas: se borra al quedarse vacío (20 min después de la hora) o a las
            # 12 h; keep_voice: se queda hasta que lo borren
            if voice and not ev["keep_voice"] and (
                    now >= ev["start_ts"] + VOICE_MAX_AGE
                    or (now >= ev["start_ts"] + VOICE_EMPTY_AFTER and not voice.members
                        and now >= self._voice_grace.get(ev["id"], 0))):
                try:
                    await voice.delete(reason=f"Fin del evento #{ev['id']}")
                    gone = True
                    log.info("Canal de voz del evento %s borrado", ev["id"])
                except discord.NotFound:
                    gone = True
                except (discord.HTTPException, *NET_ERRORS) as e:
                    log.warning("No pude borrar el canal de voz del evento %s: %s", ev["id"], e)
            if gone:
                await self.db.conn.execute("UPDATE events SET voice_channel_id = NULL WHERE id = ?", (ev["id"],))
                await self.db.conn.commit()

    # ------------------------------------------------ comando

    # ------------------------------------------------ apuntar a otros (organizador / creador)

    def can_manage_any(self, member: discord.Member, ev: dict) -> bool:
        return self.can_manage_event(member, ev) or member.id == member.guild.owner_id

    async def _managed_event(self, actor: discord.Member, evento) -> dict:
        try:
            ev = await self.db.get_event(int(str(evento).lstrip("#").split()[0]))
        except (ValueError, IndexError):
            ev = None
        if not ev or ev["guild_id"] != actor.guild.id:
            raise EventError("No encuentro esa actividad. Elígela de la lista.")
        if ev["status"] == "cancelled":
            raise EventError("Esa actividad está cancelada.")
        if not self.can_manage_any(actor, ev):
            raise EventError("Solo quien creó la actividad o un organizador pueden apuntar a otros.")
        if ev["status"] == "closed" and await self.db._one(
                "SELECT 1 FROM event_splits WHERE event_id = ? AND status != 'undone'", (ev["id"],)):
            raise EventError("Esa actividad ya tiene un reparto hecho: deshazlo antes de cambiar la lista.")
        return ev

    async def manual_signup(self, actor: discord.Member, evento, jugador: discord.Member, rol,
                            build: str | None = None) -> tuple[dict, str, str | None, bool]:
        """Apunta a otro (sin pasar por los botones). rol: índice o nombre. Devuelve (evento, rol, build, por encima
        del límite)."""
        ev = await self._managed_event(actor, evento)
        async with self.lock(ev["id"]):
            ev = await self.db.get_event(ev["id"])
            roles = json.loads(ev["roles"])
            try:
                idx = int(rol)
            except (TypeError, ValueError):
                idx = next((i for i, r in enumerate(roles) if r["name"].lower() == str(rol).lower()), None)
            if idx is None or idx >= len(roles) or idx < ABSENT:
                raise EventError("Ese rol no existe en esta actividad. Elígelo de la lista.")
            if build and idx >= 0:
                names = [build_name(b) for b in roles[idx].get("builds") or []]
                build = next((n for n in names if n.lower() == build.lower()), None)
                if not build:
                    raise EventError(f"Esa build no está en {roles[idx]['name']}. Elígela de la lista.")
            else:
                build = None
            cur = next((x for x in await self.db.signups(ev["id"]) if x["user_id"] == jugador.id), None)
            full = idx >= 0 and not (cur and cur["role_idx"] == idx) and await self.role_full(ev["id"], roles, idx)
            await self.db.set_signup(ev["id"], jugador.id, idx, jugador.display_name, build)
            rname = role_name(roles, idx)
            await self.db.log_signup(ev["id"], jugador.id, jugador.name, jugador.display_name,
                                     "change" if cur else "join", idx, rname, build)
            await self._after_manual_change(ev)
        log.info("%s apuntó a %s en el evento %s como %s", actor, jugador, ev["id"], rname)
        return ev, rname, build, full

    async def manual_remove(self, actor: discord.Member, evento, user_id: int) -> dict:
        ev = await self._managed_event(actor, evento)
        async with self.lock(ev["id"]):
            cur = next((x for x in await self.db.signups(ev["id"]) if x["user_id"] == user_id), None)
            if not cur or not await self.db.remove_signup(ev["id"], user_id):
                raise EventError("No estaba apuntado en esa actividad.")
            m = self.guild.get_member(user_id) if self.guild else None
            await self.db.log_signup(ev["id"], user_id, m.name if m else cur["name"], cur["name"], "leave", None, None)
            await self._after_manual_change(ev)
        log.info("%s quitó a %s del evento %s", actor, user_id, ev["id"])
        return ev

    async def _after_manual_change(self, ev: dict) -> None:
        ev = await self.db.get_event(ev["id"])
        if ev["status"] == "closed":
            await self.save_roster(ev)  # ya empezó: la lista final (para el split) también cambia
        await self.refresh_message(ev)
        if ev.get("voice_channel_id"):
            await self.sync_voice(ev)

    async def ac_event(self, interaction: discord.Interaction, current: str):
        rows = await self.db._all(
            "SELECT id, title, start_ts, status FROM events WHERE guild_id = ? AND status != 'cancelled' "
            "AND start_ts > ? ORDER BY start_ts DESC LIMIT 50", (interaction.guild_id, int(time.time()) - 2 * 86400))
        out = []
        for r in rows:
            when = datetime.fromtimestamp(r["start_ts"], local_tz()).strftime("%d/%m %H:%M")
            label = f"#{r['id']} {r['title']} · {when}" + (" · cerrada" if r["status"] == "closed" else "")
            if current.lower() in label.lower():
                out.append(app_commands.Choice(name=label[:100], value=str(r["id"])))
        return out[:25]

    async def ac_role(self, interaction: discord.Interaction, current: str):
        try:
            ev = await self.db.get_event(int(interaction.namespace.evento))
        except (TypeError, ValueError):
            ev = None
        if not ev:
            return []
        opts = [(r["name"], str(i)) for i, r in enumerate(json.loads(ev["roles"]))] + \
               [("Tentativo", str(TENTATIVE)), ("Ausente", str(ABSENT))]
        return [app_commands.Choice(name=n[:100], value=v) for n, v in opts if current.lower() in n.lower()][:25]

    async def ac_build(self, interaction: discord.Interaction, current: str):
        try:
            ev = await self.db.get_event(int(interaction.namespace.evento))
            idx = int(interaction.namespace.rol)
        except (TypeError, ValueError):
            return []
        roles = json.loads(ev["roles"]) if ev else []
        if not 0 <= idx < len(roles):
            return []
        names = [build_name(b) for b in roles[idx].get("builds") or []]
        return [app_commands.Choice(name=n[:100], value=n[:100]) for n in names if current.lower() in n.lower()][:25]

    @app_commands.command(name="apuntar", description="Apunta a alguien en una actividad (organizador o creador)")
    @app_commands.guild_only()
    @app_commands.describe(evento="La actividad", jugador="A quién apuntas", rol="En qué rol",
                           build="Build (si el rol tiene builds)")
    @app_commands.autocomplete(evento=ac_event, rol=ac_role, build=ac_build)
    async def apuntar(self, interaction: discord.Interaction, evento: str, jugador: discord.Member, rol: str,
                      build: str | None = None):
        await interaction.response.defer(ephemeral=True)
        try:
            ev, rname, build, full = await self.manual_signup(interaction.user, evento, jugador, rol, build)
            await interaction.followup.send(
                f"✅ {jugador.mention} apuntado en **{ev['title']}** como **{rname}**"
                + (f" con **{build}**" if build else "")
                + (" (ese rol ya estaba completo: queda por encima del límite)" if full else "") + ".", ephemeral=True)
        except EventError as e:
            await interaction.followup.send(str(e), ephemeral=True)

    @app_commands.command(name="desapuntar", description="Quita a alguien de una actividad (organizador o creador)")
    @app_commands.guild_only()
    @app_commands.describe(evento="La actividad", jugador="A quién quitas")
    @app_commands.autocomplete(evento=ac_event)
    async def desapuntar(self, interaction: discord.Interaction, evento: str, jugador: discord.Member):
        await interaction.response.defer(ephemeral=True)
        try:
            ev = await self.manual_remove(interaction.user, evento, jugador.id)
            await interaction.followup.send(f"✅ {jugador.mention} quitado de **{ev['title']}**.", ephemeral=True)
        except EventError as e:
            await interaction.followup.send(str(e), ephemeral=True)

    @app_commands.command(name="eventos", description="Abre la web de eventos (crear eventos y plantillas)")
    @app_commands.guild_only()
    async def eventos(self, interaction: discord.Interaction):
        await self.send_link(interaction)

    async def send_link(self, interaction: discord.Interaction, go: str = ""):
        await interaction.response.defer(ephemeral=True)
        base = await self.web.public_url()
        if not base:
            await interaction.followup.send("La web de eventos no está disponible ahora mismo. "
                                            "Prueba en un minuto.", ephemeral=True)
            return
        url = base + "/login?t=" + self.web.sign(interaction.user.id, 15 * 60) + (f"&go={go}" if go else "")
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="Abrir la web de eventos", url=url, emoji="📅"))
        extra = ("\nComo organizador también puedes crear y editar plantillas."
                 if isinstance(interaction.user, discord.Member) and self.can_templates(interaction.user) else "")
        msg = await interaction.followup.send(
            f"Este enlace es **personal**, no lo compartas. Este mensaje se borra en {LINK_MESSAGE_TTL} s "
            "(una vez dentro, la sesión dura 7 días)." + extra, view=view, ephemeral=True, wait=True)
        try:
            await msg.delete(delay=LINK_MESSAGE_TTL)
        except discord.HTTPException:
            pass  # ya lo cerró la persona


async def setup(bot):
    await bot.add_cog(Events(bot))

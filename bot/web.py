"""Web de eventos: plantillas y creación de eventos. Corre dentro del bot (aiohttp).

Acceso: /eventos en Discord da un enlace personal firmado (15 min) → /login pone una cookie de sesión de 7 días.
No hace falta OAuth: la identidad la garantiza el bot, que solo enseña el enlace a quien lanza el comando.
Fuera de casa se llega por un túnel rápido de cloudflared (URL aleatoria que el bot consulta sola).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from typing import TYPE_CHECKING

import aiohttp
import discord
from aiohttp import web

from bot import config, killstats

if TYPE_CHECKING:
    from bot.cogs.events import Events

log = logging.getLogger("bot.web")

STATIC = Path(__file__).resolve().parent / "web_static"
SESSION_TTL = 7 * 24 * 3600
COOKIE = "ev_session"
# Imágenes subidas para las plantillas: se guardan junto a la base de datos y se adjuntan al publicar el evento.
IMAGES = Path(config.DB_PATH).parent / "images"
IMAGE_NAME = re.compile(r"^[0-9a-f]{24}\.(png|jpg|gif|webp)$")
MAX_IMAGE = 8 * 1024 * 1024  # Discord deja a los bots subir hasta 10 MB


def image_kind(head: bytes) -> str | None:
    """Tipo real del archivo por sus primeros bytes (no nos fiamos de la extensión)."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return None
CUSTOM_EMOJI = re.compile(r"^<(a?):(\w{1,32}):(\d{15,25})>$")
TEXT_TYPES = (discord.ChannelType.text, discord.ChannelType.news)


class BadRequest(Exception):
    pass


def _secret() -> bytes:
    path = Path(config.DB_PATH).parent / "web_secret"
    if not path.exists():
        path.write_text(secrets.token_hex(32))
        path.chmod(0o600)
    return path.read_text().strip().encode()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


# ---------------------------------------------------------------- validación

def _str(data: dict, key: str, lo: int, hi: int, label: str) -> str:
    value = str(data.get(key) or "").strip()
    if not lo <= len(value) <= hi:
        raise BadRequest(f"{label}: entre {lo} y {hi} caracteres.")
    return value


def _image(data: dict) -> str | None:
    url = str(data.get("image_url") or "").strip()
    if not url:
        return None
    if url.startswith("/images/"):
        if not IMAGE_NAME.match(url[8:]) or not (IMAGES / url[8:]).exists():
            raise BadRequest("Esa imagen subida ya no existe. Súbela otra vez.")
        return url
    if len(url) > 500 or not re.match(r"^https?://\S+$", url):
        raise BadRequest("La imagen tiene que ser un archivo subido o un enlace http(s).")
    return url


def _emoji(value: str, guild: discord.Guild) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    m = CUSTOM_EMOJI.match(value)
    if m:
        if not guild.get_emoji(int(m[3])):
            raise BadRequest(f"El emoji {m[2]} no es de este servidor; el bot no puede usarlo.")
        return value
    if len(value) > 16 or re.search(r"[A-Za-z0-9<>:]", value):
        raise BadRequest(f"«{value}» no es un emoji válido. Usa un emoji normal o uno del servidor.")
    return value


BUILD_SLOTS = ("mainhand", "offhand", "head", "armor", "shoes", "cape", "bag", "potion", "food", "mount")
SPELL_KEYS = ("q", "w", "e", "p", "a", "p2")
ITEM_ID = re.compile(r"^[A-Z0-9_@]{2,60}$")


def build_name(b) -> str:
    return b if isinstance(b, str) else str((b or {}).get("name") or "")


def clean_build(b, role: str) -> dict | None:
    """Build de un rol: {"name", "items": {hueco: id}, "spells": {hueco: {q|w|e|p|a|p2: id}}, "notes"}.
    Acepta también el formato antiguo (solo el nombre)."""
    if isinstance(b, str):
        b = {"name": b}
    if not isinstance(b, dict):
        raise BadRequest(f"Build no válida en {role}.")
    name = str(b.get("name") or "").strip()
    if not name:
        return None
    if len(name) > 80:
        raise BadRequest(f"Nombre de build demasiado largo en {role} (máx. 80 caracteres): {name[:30]}…")
    items = {}
    for slot, item in (b.get("items") or {}).items():
        if slot in BUILD_SLOTS and isinstance(item, str) and ITEM_ID.match(item):
            items[slot] = item
    spells = {}
    for slot, chosen in (b.get("spells") or {}).items():
        if slot in items and isinstance(chosen, dict):
            picked = {k: v for k, v in chosen.items() if k in SPELL_KEYS and isinstance(v, str) and ITEM_ID.match(v)}
            if picked:
                spells[slot] = picked
    notes = str(b.get("notes") or "").strip()
    if len(notes) > 500:
        raise BadRequest(f"Notas de «{name}» demasiado largas (máx. 500 caracteres).")
    out = {"name": name, "items": items, "spells": spells}
    if notes:
        out["notes"] = notes
    return out


class WebServer:
    def __init__(self, bot, cog: "Events"):
        self.bot = bot
        self.cog = cog
        self.db = bot.db
        self.key = _secret()
        self.runner: web.AppRunner | None = None
        self._url: tuple[float, str | None] = (0.0, None)
        self._breq_lock = asyncio.Lock()

    # ------------------------------------------------ firma de enlaces y sesiones

    def sign(self, user_id: int, ttl: int, purpose: str = "login") -> str:
        exp = int(time.time()) + ttl
        body = f"{user_id}.{exp}"
        mac = hmac.new(self.key, f"{purpose}:{body}".encode(), hashlib.sha256).digest()
        return f"{body}.{_b64(mac)}"

    def verify(self, token: str | None, purpose: str) -> int | None:
        try:
            uid, exp, mac = (token or "").split(".")
            good = _b64(hmac.new(self.key, f"{purpose}:{uid}.{exp}".encode(), hashlib.sha256).digest())
            if hmac.compare_digest(mac, good) and int(exp) > time.time():
                return int(uid)
        except ValueError:
            pass
        return None

    async def public_url(self) -> str | None:
        if config.WEB_PUBLIC_URL:
            return config.WEB_PUBLIC_URL
        at, url = self._url
        if url and time.time() - at < 60:
            return url
        try:
            timeout = aiohttp.ClientTimeout(total=5)
            async with aiohttp.ClientSession(timeout=timeout) as s, s.get(config.TUNNEL_METRICS_URL) as r:
                host = (await r.json(content_type=None)).get("hostname")
        except Exception as e:  # noqa: BLE001 - el túnel puede no estar listo
            log.warning("No pude leer la URL del túnel: %s", e)
            return url
        url = f"https://{host}" if host else None
        self._url = (time.time(), url)
        return url

    # ------------------------------------------------ servidor

    async def start(self) -> None:
        app = web.Application(middlewares=[self.ratelimit, self.errors], client_max_size=256 * 1024)
        r = app.router
        r.add_get("/", self.index)
        r.add_get("/login", self.login)
        r.add_get("/logout", self.logout)
        r.add_static("/static/", STATIC)
        r.add_get("/api/me", self.me)
        r.add_get("/api/templates", self.templates)
        r.add_post("/api/templates", self.template_save)
        r.add_put("/api/templates/{id:\\d+}", self.template_save)
        r.add_delete("/api/templates/{id:\\d+}", self.template_delete)
        r.add_post("/api/images", self.image_upload)
        r.add_get("/images/{name}", self.image_get)
        r.add_get("/api/contents", self.contents)
        r.add_post("/api/contents", self.content_save)
        r.add_put("/api/contents/{id:\\d+}", self.content_save)
        r.add_delete("/api/contents/{id:\\d+}", self.content_delete)
        r.add_put("/api/contents/{id:\\d+}/builds", self.content_builds)
        r.add_get("/api/build-requests", self.breq_list)
        r.add_post("/api/build-requests", self.breq_create)
        r.add_post("/api/build-requests/{id:\\d+}/accept", self.breq_accept)
        r.add_post("/api/build-requests/{id:\\d+}/reject", self.breq_reject)
        r.add_post("/api/build-requests/{id:\\d+}/cancel", self.breq_cancel)
        r.add_get("/api/events", self.events)
        r.add_post("/api/events", self.event_create)
        r.add_put("/api/events/{id:\\d+}", self.event_edit)
        r.add_post("/api/events/{id:\\d+}/cancel", self.event_cancel)
        r.add_get("/api/events/{id:\\d+}/signups", self.event_signups)
        r.add_post("/api/events/{id:\\d+}/signups", self.event_signup_add)
        r.add_delete("/api/events/{id:\\d+}/signups/{uid:\\d+}", self.event_signup_remove)
        r.add_get("/api/split", self.split_overview)
        r.add_put("/api/split/discounts", self.split_discounts)
        r.add_get("/api/split/event/{id:\\d+}", self.split_page)
        r.add_post("/api/split/new", self.split_new)
        r.add_post("/api/split/event/{id:\\d+}/preview", self.split_preview)
        r.add_post("/api/split/event/{id:\\d+}/pay", self.split_pay)
        r.add_post("/api/split/{id:\\d+}/undo", self.split_undo)
        r.add_post("/api/split/{id:\\d+}/credit", self.split_credit)
        r.add_post("/api/split/{id:\\d+}/donate", self.split_donate)
        r.add_post("/api/split/event/{id:\\d+}/skip", self.split_skip)
        r.add_post("/api/split/event/{id:\\d+}/nosplit", self.split_nosplit)
        r.add_post("/api/split/event/{id:\\d+}/restore", self.split_restore)
        r.add_get("/api/kills", self.kills)
        r.add_get("/api/board", self.board)
        r.add_get("/api/money", self.money_log)
        r.add_get("/api/regear", self.regear_list)
        r.add_get("/api/regear/{id:\\d+}", self.regear_value)
        r.add_post("/api/regear/{id:\\d+}/pay", self.regear_pay)
        r.add_post("/api/regear/{id:\\d+}/reject", self.regear_reject)
        r.add_post("/api/regear/{id:\\d+}/undo", self.regear_undo)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, "0.0.0.0", config.WEB_PORT).start()
        log.info("Web de eventos escuchando en el puerto %d", config.WEB_PORT)

    async def stop(self) -> None:
        if self.runner:
            await self.runner.cleanup()

    # Límite de peticiones por IP (anti-abuso / mini anti-DDoS; Cloudflare ya filtra lo gordo delante del túnel).
    # (ruta que empieza por, peticiones, segundos); se aplica la primera que encaje.
    RATE_LIMITS = (("/login", 20, 60), ("/api/", 240, 60), ("/", 400, 60))
    RATE_WRITE = (60, 60)  # además: POST/PUT/DELETE por IP

    @staticmethod
    def client_ip(request: web.Request) -> str:
        """IP real: el túnel de Cloudflare la pasa en CF-Connecting-IP (si no, la de la conexión)."""
        return (request.headers.get("CF-Connecting-IP") or request.remote or "?").strip()

    def _hit(self, key: tuple, limit: int, window: int) -> bool:
        now = time.time()
        q = self._rate.setdefault(key, [])
        while q and q[0] < now - window:
            q.pop(0)
        if len(q) >= limit:
            return False
        q.append(now)
        return True

    @web.middleware
    async def ratelimit(self, request: web.Request, handler):
        if not hasattr(self, "_rate"):
            self._rate, self._rate_clean, self._rate_warned = {}, time.time(), {}
        ip = self.client_ip(request)
        now = time.time()
        if now - self._rate_clean > 300:  # limpiar IPs viejas
            self._rate = {k: q for k, q in self._rate.items() if q and q[-1] > now - 120}
            self._rate_clean = now
        path = request.path
        prefix, limit, window = next(r for r in self.RATE_LIMITS if path.startswith(r[0]))
        ok = self._hit((ip, prefix), limit, window)
        if ok and request.method not in ("GET", "HEAD"):
            ok = self._hit((ip, "write"), *self.RATE_WRITE)
        if not ok:
            if now - self._rate_warned.get(ip, 0) > 600:
                self._rate_warned[ip] = now
                log.warning("Web: demasiadas peticiones desde %s (%s %s)", ip, request.method, path)
            return web.json_response({"error": "Demasiadas peticiones. Espera un minuto."}, status=429,
                                     headers={"Retry-After": "60"})
        return await handler(request)

    @web.middleware
    async def errors(self, request: web.Request, handler):
        from bot.cogs.events import EventError
        # Solo JSON (o una imagen en /api/images): un formulario de otra web no puede mandar esos tipos sin permiso
        ok_type = request.content_type == "application/json" or (
            request.path == "/api/images" and request.content_type in ("image/png", "image/jpeg", "image/gif", "image/webp"))
        if request.method not in ("GET", "HEAD") and not ok_type:
            return web.json_response({"error": "Petición no válida."}, status=415)  # bloquea formularios de otras webs
        try:
            resp = await handler(request)
        except (BadRequest, EventError) as e:
            resp = web.json_response({"error": str(e)}, status=400)
        except web.HTTPException:
            raise
        except Exception:
            log.exception("Error en %s %s", request.method, request.path)
            resp = web.json_response({"error": "Error inesperado en el bot."}, status=500)
        resp.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; img-src * data:; style-src 'self' 'unsafe-inline'; "
                                "frame-ancestors 'none'")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        if request.path.startswith(("/static/", "/api/")):
            resp.headers.setdefault("Cache-Control", "no-cache")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        return resp

    async def auth(self, request: web.Request) -> discord.Member:
        uid = self.verify(request.cookies.get(COOKIE), "session")
        if not uid:
            raise web.HTTPUnauthorized(text=json.dumps({"error": "Sesión caducada. Usa /eventos en Discord."}),
                                       content_type="application/json")
        member = await self.cog.member(uid)
        if not member:
            raise web.HTTPForbidden(text=json.dumps({"error": "Ya no estás en el servidor."}),
                                    content_type="application/json")
        if member.id != member.guild.owner_id:  # desde v1.8.0 la web es solo del dueño
            raise web.HTTPForbidden(text=json.dumps({"error": "Esta web es solo para el dueño del servidor."}),
                                    content_type="application/json")
        return member

    async def body(self, request: web.Request) -> dict:
        try:
            data = await request.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise BadRequest("JSON no válido.")
        if not isinstance(data, dict):
            raise BadRequest("JSON no válido.")
        return data

    # ------------------------------------------------ páginas

    async def index(self, request: web.Request):
        # ?v=<fecha del archivo> en app.js y style.css: cada despliegue obliga al navegador a bajar la versión nueva
        html = (STATIC / "index.html").read_text()
        for name in ("app.js", "style.css"):
            v = int((STATIC / name).stat().st_mtime)
            html = html.replace(f"/static/{name}", f"/static/{name}?v={v}")
        return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-cache"})

    async def login(self, request: web.Request):
        uid = self.verify(request.query.get("t"), "login")
        if not uid:
            return web.Response(text="Enlace caducado o no válido. Vuelve a usar /eventos en Discord.", status=401)
        member = await self.cog.member(uid)
        if not member or member.id != member.guild.owner_id:
            return web.Response(text="Esta web es solo para el dueño del servidor.", status=403)
        go = request.query.get("go", "")
        dest = f"/#{go}" if re.fullmatch(r"split-\d{1,9}", go) else "/"  # solo destinos conocidos
        resp = web.Response(status=302, headers={"Location": dest, "Referrer-Policy": "no-referrer"})
        resp.set_cookie(COOKIE, self.sign(uid, SESSION_TTL, "session"), max_age=SESSION_TTL, httponly=True,
                        secure=request.secure or request.headers.get("X-Forwarded-Proto") == "https"
                        or "cf-ray" in request.headers, samesite="Lax")
        return resp

    async def logout(self, request: web.Request):
        resp = web.Response(status=302, headers={"Location": "/"})
        resp.del_cookie(COOKIE)
        return resp

    # ------------------------------------------------ API

    async def me(self, request: web.Request):
        member = await self.auth(request)
        guild = member.guild
        # Canales donde puede publicar eventos (ver + escribir)
        channels = [
            {"id": str(c.id), "name": c.name, "category": c.category.name if c.category else ""}
            for c in sorted(guild.channels, key=lambda c: (c.category.position if c.category else -1, c.position))
            if c.type in TEXT_TYPES and self.cog.can_post_in(member, c)
        ]
        roles = [{"id": str(r.id), "name": r.name, "color": f"#{r.color.value:06x}" if r.color.value else None}
                 for r in reversed(guild.roles) if not r.is_default() and not r.managed]
        emojis = [{"code": str(e), "name": e.name, "url": e.url} for e in guild.emojis if e.available]
        return web.json_response({
            "id": str(member.id), "name": member.display_name, "avatar": member.display_avatar.url,
            "guild": guild.name, "guild_icon": guild.icon.url if guild.icon else None,
            "can_templates": self.cog.can_templates(member), "is_owner": member.id == guild.owner_id,
            "channels": channels, "roles": roles, "event_mention": [str(r) for r in config.EVENT_MENTION_ROLE_IDS],
            "emojis": emojis,
            "build_requests": (await self.db._one("SELECT COUNT(*) AS n FROM build_requests WHERE guild_id = ? AND "
                                                  "status = 'pending'", (guild.id,)))["n"] if self.is_organizer(member) else 0,
        })

    def _tpl_out(self, tpl: dict, member: discord.Member) -> dict:
        return {
            "id": tpl["id"], "name": tpl["name"], "content_id": tpl.get("content_id"), "title": tpl["title"], "description": tpl["description"],
            "mention": json.loads(tpl["mention"]), "roles": json.loads(tpl["roles"]),
            "color": f"#{tpl['color']:06x}", "image_url": tpl["image_url"] or "",
        }

    async def templates(self, request: web.Request):
        member = await self.auth(request)
        return web.json_response([self._tpl_out(t, member) for t in await self.db.list_templates(member.guild.id)])

    async def template_save(self, request: web.Request):
        member = await self.organizer(request)
        guild = member.guild
        data = await self.body(request)
        tid = int(request.match_info.get("id", 0)) or None
        if tid and not await self.db.get_template(guild.id, tid):
            raise BadRequest("Esa plantilla ya no existe.")

        mention = [str(r) for r in config.EVENT_MENTION_ROLE_IDS]  # los eventos siempre avisan a estos roles
        try:
            content = await self.db.get_content(guild.id, int(data.get("content_id") or 0))
        except (TypeError, ValueError):
            content = None
        if not content:
            raise BadRequest("Elige el contenido de la plantilla (Grupales, Estática…).")
        content_roles = {r["name"].lower(): r for r in json.loads(content["roles"])}
        roles_in = data.get("roles") or []
        if not 1 <= len(roles_in) <= 20:
            raise BadRequest("La plantilla necesita entre 1 y 20 roles.")
        roles, seen = [], set()
        for r in roles_in:
            src = content_roles.get(str(r.get("name") or "").strip().lower())
            if not src:
                raise BadRequest(f"El rol «{r.get('name')}» no es de {content['name']}.")
            if src["name"].lower() in seen:
                raise BadRequest(f"El rol {src['name']} está repetido.")
            seen.add(src["name"].lower())
            name = src["name"]
            try:
                limit = int(r.get("max") or 0)
            except (TypeError, ValueError):
                raise BadRequest(f"Plazas de {name}: tiene que ser un número.")
            if not 0 <= limit <= 99:
                raise BadRequest(f"Plazas de {name}: entre 0 (sin límite) y 99.")
            roles.append({"emoji": src["emoji"], "name": name, "max": limit})
        try:
            color = int(str(data.get("color") or "#5865f2").lstrip("#"), 16)
        except ValueError:
            raise BadRequest("Color no válido.")
        if not 0 <= color <= 0xFFFFFF:
            raise BadRequest("Color no válido.")

        saved = await self.db.save_template(guild.id, tid, {
            "name": _str(data, "name", 1, 60, "Nombre de la plantilla"),
            "title": _str(data, "title", 1, 256, "Título"),
            "description": _str(data, "description", 0, 3500, "Descripción"),
            "channel_id": 0, "mention": json.dumps(mention), "roles": json.dumps(roles, ensure_ascii=False),
            "color": color, "image_url": _image(data), "extras": "[]", "content_id": content["id"],
        }, member.id)
        log.info("Plantilla %s guardada por %s", saved, member)
        return web.json_response(self._tpl_out(await self.db.get_template(guild.id, saved), member))

    # ------------------------------------------------ imágenes de las plantillas

    async def image_upload(self, request: web.Request):
        """Sube una imagen (PNG, JPG, GIF animado o WebP; máx. 8 MB). El cuerpo es el archivo tal cual."""
        await self.organizer(request)
        data = bytearray()
        async for chunk in request.content.iter_chunked(64 * 1024):
            data += chunk
            if len(data) > MAX_IMAGE:
                raise BadRequest("La imagen pesa más de 8 MB. Usa una más pequeña.")
        kind = image_kind(bytes(data[:16]))
        if not kind:
            raise BadRequest("Ese archivo no es una imagen PNG, JPG, GIF o WebP.")
        name = f"{hashlib.sha256(data).hexdigest()[:24]}.{kind}"
        IMAGES.mkdir(parents=True, exist_ok=True)
        path = IMAGES / name
        if not path.exists():
            path.write_bytes(bytes(data))
        return web.json_response({"url": f"/images/{name}"})

    async def image_get(self, request: web.Request):
        name = request.match_info["name"]
        if not IMAGE_NAME.match(name) or not (IMAGES / name).exists():
            raise web.HTTPNotFound()
        return web.FileResponse(IMAGES / name, headers={"Cache-Control": "public, max-age=31536000, immutable"})

    # ------------------------------------------------ contenidos (los crea el dueño; los ven los organizadores)

    @staticmethod
    def _content_out(c: dict) -> dict:
        return {"id": c["id"], "name": c["name"], "emoji": c["emoji"], "roles": json.loads(c["roles"]),
                "used": c.get("used", 0)}

    async def contents(self, request: web.Request):
        member = await self.auth(request)
        return web.json_response([self._content_out(c) for c in await self.db.list_contents(member.guild.id)])

    async def content_save(self, request: web.Request):
        member = await self.organizer(request)
        guild = member.guild
        data = await self.body(request)
        cid = int(request.match_info.get("id", 0)) or None
        if cid and not await self.db.get_content(guild.id, cid):
            raise BadRequest("Ese contenido ya no existe.")
        name = _str(data, "name", 1, 40, "Nombre del contenido")
        if any(c["name"].lower() == name.lower() and c["id"] != cid for c in await self.db.list_contents(guild.id)):
            raise BadRequest(f"Ya hay un contenido llamado {name}.")
        roles_in = data.get("roles") or []
        if not 1 <= len(roles_in) <= 20:
            raise BadRequest("El contenido necesita entre 1 y 20 roles.")
        old_builds = {}
        if cid:  # las builds se editan aparte (pestaña Builds): se conservan las de los roles que siguen
            old_builds = {r["name"].lower(): r.get("builds") or []
                          for r in json.loads((await self.db.get_content(guild.id, cid))["roles"])}
        roles, seen = [], set()
        for r in roles_in:
            rname = str(r.get("name") or "").strip()
            if not 1 <= len(rname) <= 40:
                raise BadRequest("Cada rol necesita un nombre de 1 a 40 caracteres.")
            if rname.lower() in seen:
                raise BadRequest(f"El rol {rname} está repetido.")
            seen.add(rname.lower())
            roles.append({"emoji": _emoji(str(r.get("emoji") or ""), guild), "name": rname,
                          "builds": old_builds.get(rname.lower(), [])})
        saved = await self.db.save_content(guild.id, cid, name, _emoji(str(data.get("emoji") or ""), guild),
                                           json.dumps(roles, ensure_ascii=False))
        log.info("Contenido %s guardado por %s", saved, member)
        updated = await self.cog.sync_content(guild.id, saved)
        return web.json_response({**self._content_out(await self.db.get_content(guild.id, saved)), "events_updated": updated})

    async def organizer(self, request: web.Request) -> discord.Member:
        """Dueño u Organizador (los que pueden hacer plantillas)."""
        member = await self.auth(request)
        if member.id != member.guild.owner_id and not self.cog.can_templates(member):
            raise web.HTTPForbidden(text=json.dumps({"error": "Solo el dueño y los Organizadores pueden hacer esto."}),
                                    content_type="application/json")
        return member

    async def content_builds(self, request: web.Request):
        """Pestaña Builds: guarda las builds de cada rol de un contenido (dueño u Organizador)."""
        member = await self.auth(request)
        if member.id != member.guild.owner_id and not self.cog.can_templates(member):
            raise web.HTTPForbidden(text=json.dumps({"error": "Solo el dueño y los Organizadores pueden editar builds."}),
                                    content_type="application/json")
        guild = member.guild
        cid = int(request.match_info["id"])
        content = await self.db.get_content(guild.id, cid)
        if not content:
            raise BadRequest("Ese contenido ya no existe.")
        data = await self.body(request)
        given = {str(r.get("name") or "").strip().lower(): r.get("builds") or [] for r in data.get("roles") or []}
        roles = json.loads(content["roles"])
        for role in roles:
            builds, bseen = [], set()
            for b in given.get(role["name"].lower(), role.get("builds") or []):
                b = clean_build(b, role["name"])
                if not b:
                    continue
                if b["name"].lower() in bseen:
                    raise BadRequest(f"{role['name']}: hay dos builds llamadas «{b['name']}».")
                bseen.add(b["name"].lower())
                builds.append(b)
            if len(builds) > 25:
                raise BadRequest(f"{role['name']}: máximo 25 builds (es lo que cabe en el menú de Discord).")
            role["builds"] = builds
        await self.db.save_content(guild.id, cid, content["name"], content["emoji"],
                                   json.dumps(roles, ensure_ascii=False))
        log.info("Builds de %s guardadas por %s", content["name"], member)
        updated = await self.cog.sync_content(guild.id, cid)
        return web.json_response({**self._content_out(await self.db.get_content(guild.id, cid)), "events_updated": updated})

    # ------------------------------------------------ propuestas de builds (cualquiera propone, Organizador decide)

    def is_organizer(self, member: discord.Member) -> bool:
        return member.id == member.guild.owner_id or self.cog.can_templates(member)

    def _breq_out(self, r: dict, contents: dict) -> dict:
        c = contents.get(r["content_id"])
        role = next((x for x in json.loads(c["roles"]) if x["name"].lower() == r["role_name"].lower()), None) if c else None
        return {"id": r["id"], "content_id": r["content_id"], "content": c["name"] if c else "(borrado)",
                "content_emoji": c["emoji"] if c else "", "role": r["role_name"], "role_emoji": (role or {}).get("emoji", ""),
                "build": json.loads(r["build"]), "user_id": str(r["user_id"]), "user": r["user_name"],
                "status": r["status"], "reason": r["reason"] or "", "created_at": int(r["created_at"]),
                "decided_at": int(r["decided_at"] or 0),
                "decided_by": (lambda m: m.display_name if m else "")(self.bot.get_guild(r["guild_id"]).get_member(r["decided_by"]))
                if r["decided_by"] and self.bot.get_guild(r["guild_id"]) else ""}

    async def breq_list(self, request: web.Request):
        """Organizador: las pendientes de todos y las últimas decididas. Resto: las suyas."""
        member = await self.auth(request)
        gid = member.guild.id
        contents = {c["id"]: c for c in await self.db.list_contents(gid)}
        if self.is_organizer(member):
            rows = await self.db._all(
                "SELECT * FROM build_requests WHERE guild_id = ? AND (status = 'pending' OR decided_at >= ?) "
                "ORDER BY status != 'pending', COALESCE(decided_at, created_at) DESC LIMIT 60", (gid, time.time() - 14 * 86400))
        else:
            rows = await self.db._all("SELECT * FROM build_requests WHERE guild_id = ? AND user_id = ? "
                                      "AND status != 'cancelled' ORDER BY id DESC LIMIT 20", (gid, member.id))
        return web.json_response([self._breq_out(r, contents) for r in rows])

    async def _breq_role(self, gid: int, content_id, role_name: str) -> tuple[dict, list, dict]:
        try:
            content = await self.db.get_content(gid, int(content_id))
        except (TypeError, ValueError):
            content = None
        if not content:
            raise BadRequest("Ese contenido ya no existe.")
        roles = json.loads(content["roles"])
        role = next((r for r in roles if r["name"].lower() == str(role_name or "").strip().lower()), None)
        if not role:
            raise BadRequest("Ese rol ya no existe en el contenido.")
        return content, roles, role

    async def breq_create(self, request: web.Request):
        member = await self.auth(request)
        gid = member.guild.id
        data = await self.body(request)
        content, _, role = await self._breq_role(gid, data.get("content_id"), data.get("role"))
        b = clean_build(data.get("build"), role["name"])
        if not b:
            raise BadRequest("Ponle un nombre a la build.")
        if not b["items"].get("mainhand"):
            raise BadRequest("Elige al menos el arma.")
        if any(build_name(x).lower() == b["name"].lower() for x in role.get("builds") or []):
            raise BadRequest(f"Ya hay una build llamada «{b['name']}» en {role['name']}: ponle otro nombre.")
        mine = await self.db._one("SELECT COUNT(*) AS n FROM build_requests WHERE guild_id = ? AND user_id = ? "
                                  "AND status = 'pending'", (gid, member.id))
        if mine["n"] >= 5:
            raise BadRequest("Ya tienes 5 propuestas esperando: espera a que las revisen.")
        cur = await self.db.conn.execute(
            "INSERT INTO build_requests (guild_id, content_id, role_name, build, user_id, user_name, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)", (gid, content["id"], role["name"], json.dumps(b, ensure_ascii=False),
                                             member.id, member.display_name, time.time()))
        await self.db.conn.commit()
        log.info("%s propone la build «%s» para %s · %s", member, b["name"], content["name"], role["name"])
        return web.json_response({"ok": True, "id": cur.lastrowid})

    async def _breq_pending(self, request: web.Request) -> dict:
        r = await self.db._one("SELECT * FROM build_requests WHERE id = ?", (int(request.match_info["id"]),))
        member = request["member"]
        if not r or r["guild_id"] != member.guild.id:
            raise BadRequest("Esa propuesta no existe.")
        if r["status"] != "pending":
            raise BadRequest("Esa propuesta ya está decidida.")
        return r

    async def _breq_dm(self, guild: discord.Guild, user_id: int, text: str) -> None:
        m = guild.get_member(user_id)
        try:
            m = m or await guild.fetch_member(user_id)
            await m.send(text)
        except (discord.HTTPException, AttributeError) as e:
            log.info("No pude avisar por MD de la propuesta de build a %s: %s", user_id, e)

    async def breq_accept(self, request: web.Request):
        """Acepta (el Organizador puede retocarla antes: llega la build final en el cuerpo)."""
        member = await self.organizer(request)
        request["member"] = member
        async with self._breq_lock:
            r = await self._breq_pending(request)
            content, roles, role = await self._breq_role(member.guild.id, r["content_id"], r["role_name"])
            data = await self.body(request)
            b = clean_build(data.get("build") or json.loads(r["build"]), role["name"])
            if not b:
                raise BadRequest("Ponle un nombre a la build.")
            builds = role.get("builds") or []
            if any(build_name(x).lower() == b["name"].lower() for x in builds):
                raise BadRequest(f"Ya hay una build llamada «{b['name']}» en {role['name']}: cámbiale el nombre.")
            if len(builds) >= 25:
                raise BadRequest(f"{role['name']} ya tiene 25 builds (lo máximo del menú de Discord).")
            role["builds"] = builds + [b]
            await self.db.save_content(member.guild.id, content["id"], content["name"], content["emoji"],
                                       json.dumps(roles, ensure_ascii=False))
            await self.db.conn.execute("UPDATE build_requests SET status = 'accepted', build = ?, decided_by = ?, "
                                       "decided_at = ? WHERE id = ?",
                                       (json.dumps(b, ensure_ascii=False), member.id, time.time(), r["id"]))
            await self.db.conn.commit()
        log.info("%s acepta la build «%s» de %s", member, b["name"], r["user_name"])
        updated = await self.cog.sync_content(member.guild.id, content["id"])
        await self._breq_dm(member.guild, r["user_id"],
                            f"✅ **{member.display_name}** ha aceptado tu build **{b['name']}** para "
                            f"**{content['name']} · {role['name']}**. Ya se puede elegir al apuntarse.")
        return web.json_response({"ok": True, "events_updated": updated})

    async def breq_reject(self, request: web.Request):
        member = await self.organizer(request)
        request["member"] = member
        reason = str((await self.body(request)).get("reason") or "").strip()[:300]
        async with self._breq_lock:
            r = await self._breq_pending(request)
            await self.db.conn.execute("UPDATE build_requests SET status = 'rejected', reason = ?, decided_by = ?, "
                                       "decided_at = ? WHERE id = ?", (reason or None, member.id, time.time(), r["id"]))
            await self.db.conn.commit()
        name = json.loads(r["build"]).get("name", "")
        log.info("%s rechaza la build «%s» de %s", member, name, r["user_name"])
        await self._breq_dm(member.guild, r["user_id"],
                            f"❌ **{member.display_name}** no ha aceptado tu build **{name}**."
                            + (f"\nMotivo: {reason}" if reason else ""))
        return web.json_response({"ok": True})

    async def breq_cancel(self, request: web.Request):
        """Quien la propuso puede retirarla mientras está pendiente."""
        member = await self.auth(request)
        request["member"] = member
        async with self._breq_lock:
            r = await self._breq_pending(request)
            if r["user_id"] != member.id:
                raise web.HTTPForbidden(text=json.dumps({"error": "Esa propuesta no es tuya."}),
                                        content_type="application/json")
            await self.db.conn.execute("UPDATE build_requests SET status = 'cancelled', decided_at = ? WHERE id = ?",
                                       (time.time(), r["id"]))
            await self.db.conn.commit()
        return web.json_response({"ok": True})

    async def content_delete(self, request: web.Request):
        member = await self.owner(request)  # borrar: solo el dueño
        cid = int(request.match_info["id"])
        used = [c for c in await self.db.list_contents(member.guild.id) if c["id"] == cid]
        if not used:
            raise BadRequest("Ese contenido ya no existe.")
        if used[0]["used"]:
            raise BadRequest(f"Lo usan {used[0]['used']} plantilla(s). Cámbialas de contenido o bórralas antes.")
        await self.db.delete_content(member.guild.id, cid)
        log.info("Contenido %s borrado por %s", cid, member)
        return web.json_response({"ok": True})

    async def template_delete(self, request: web.Request):
        member = await self.organizer(request)
        if not await self.db.delete_template(member.guild.id, int(request.match_info["id"])):
            raise BadRequest("Esa plantilla ya no existe.")
        log.info("Plantilla %s borrada por %s", request.match_info["id"], member)
        return web.json_response({"ok": True})

    async def events(self, request: web.Request):
        member = await self.auth(request)
        guild = member.guild
        out = []
        for ev in await self.db.upcoming_events(guild.id, int(time.time()) - 6 * 3600):
            if ev["status"] != "open":
                continue  # en «Próximos» solo lo que aún no ha empezado; los cerrados se reparten en Splits
            channel = guild.get_channel(ev["channel_id"])
            if not self.cog.can_use_channel(member, channel):
                continue
            creator = guild.get_member(ev["creator_id"])
            out.append({
                "id": ev["id"], "title": ev["title"], "description": ev["description"],
                "start_ts": ev["start_ts"], "status": ev["status"], "signed": ev["signed"],
                "template_id": ev["template_id"],
                "role_counts": await self._role_counts(ev["id"]),
                "channel_name": channel.name, "image_url": ev["image_url"] or "",
                "roles": json.loads(ev["roles"]), "color": f"#{ev['color']:06x}",
                "creator": creator.display_name if creator else "?",
                "url": f"https://discord.com/channels/{guild.id}/{channel.id}/{ev['message_id']}",
                "can_manage": self.cog.can_manage_any(member, ev),
            })
        return web.json_response(out)

    async def event_signups(self, request: web.Request):
        """Apuntados de una actividad, para apuntar o quitar a otros desde la web (organizador o creador)."""
        member = await self.auth(request)
        ev = await self.cog._managed_event(member, request.match_info["id"])
        roles = json.loads(ev["roles"])
        out = [{"user_id": str(x["user_id"]), "name": x["name"], "role_idx": x["role_idx"], "build": x.get("build"),
                "role": roles[x["role_idx"]]["name"] if 0 <= x["role_idx"] < len(roles)
                else {-1: "Tentativo", -2: "Ausente"}.get(x["role_idx"], "?")} for x in await self.db.signups(ev["id"])]
        return web.json_response({
            "status": ev["status"], "signups": out,
            "roles": [{"name": r["name"], "emoji": r.get("emoji") or "", "max": r.get("max") or 0,
                       "builds": [build_name(b) for b in r.get("builds") or []]} for r in roles],
            "members": sorted(({"user_id": str(m.id), "name": m.display_name, "username": m.name}
                               for m in member.guild.members if not m.bot), key=lambda m: m["name"].lower()),
        })

    async def event_signup_add(self, request: web.Request):
        member = await self.auth(request)
        data = await self.body(request)
        try:
            target = member.guild.get_member(int(data.get("user_id")))
            idx = int(data.get("role_idx"))
        except (TypeError, ValueError):
            target = None
        if not target:
            raise BadRequest("Elige a quién apuntas (de la lista).")
        _, rname, build, full = await self.cog.manual_signup(member, request.match_info["id"], target, idx,
                                                             (data.get("build") or None))
        return web.json_response({"ok": True, "role": rname, "build": build, "over": full})

    async def event_signup_remove(self, request: web.Request):
        member = await self.auth(request)
        await self.cog.manual_remove(member, request.match_info["id"], int(request.match_info["uid"]))
        return web.json_response({"ok": True})

    async def _role_counts(self, eid: int) -> dict:
        out = {}
        for s in await self.db.signups(eid):
            if s["role_idx"] >= 0:
                out[s["role_idx"]] = out.get(s["role_idx"], 0) + 1
        return out

    @staticmethod
    def _start(data: dict) -> int:
        try:
            start_ts = int(data.get("start_ts"))
        except (TypeError, ValueError):
            raise BadRequest("Pon la fecha y la hora del evento.")
        if start_ts > time.time() + 366 * 24 * 3600:
            raise BadRequest("La fecha está demasiado lejos.")
        return start_ts

    async def event_create(self, request: web.Request):
        member = await self.auth(request)
        data = await self.body(request)
        try:
            tid = int(data.get("template_id"))
        except (TypeError, ValueError):
            raise BadRequest("Elige una plantilla.")
        try:
            channel_id = int(data.get("channel_id"))
        except (TypeError, ValueError):
            raise BadRequest("Elige el canal donde se publica el evento.")
        slots = data.get("roles")
        if slots is not None and not isinstance(slots, list):
            raise BadRequest("Roles no válidos.")
        return web.json_response(await self.cog.publish(member, tid, channel_id, self._start(data), slots))

    async def event_edit(self, request: web.Request):
        member = await self.auth(request)
        data = await self.body(request)
        slots = data.get("roles")
        if slots is not None and not isinstance(slots, list):
            raise BadRequest("Roles no válidos.")
        await self.cog.edit_event(
            member, int(request.match_info["id"]), self._start(data),
            title=_str(data, "title", 1, 256, "Título") if "title" in data else None,
            description=_str(data, "description", 0, 3500, "Descripción") if "description" in data else None,
            slots=slots)
        return web.json_response({"ok": True})

    # ------------------------------------------------ splits (solo el dueño del servidor)

    async def owner(self, request: web.Request) -> discord.Member:
        member = await self.auth(request)
        if member.id != member.guild.owner_id:
            raise web.HTTPForbidden(text=json.dumps({"error": "Esta página es solo para el dueño del servidor."}),
                                    content_type="application/json")
        return member

    @property
    def split_cog(self):
        cog = self.bot.get_cog("Split")
        if cog is None:
            raise web.HTTPNotFound(text=json.dumps({"error": "Los splits están desactivados."}),
                                   content_type="application/json")
        return cog

    async def split_overview(self, request: web.Request):
        member = await self.owner(request)
        gid = member.guild.id
        since = int(time.time()) - 30 * 24 * 3600
        events = []
        for ev in await self.db._all("SELECT * FROM events WHERE guild_id = ? AND status = 'closed' AND start_ts >= ? "
                                     "ORDER BY start_ts DESC LIMIT 40", (gid, since)):
            done = await self.db.split_of(ev["id"])
            events.append({"id": ev["id"], "title": ev["title"], "start_ts": ev["start_ts"],
                           "players": len(await self.db.roster(ev["id"])), "split": bool(done),
                           "skip": bool(ev["split_skip"]), "no_split": bool(ev["no_split"])})
        cancelled = []
        for ev in await self.db._all("SELECT e.*, (SELECT COUNT(*) FROM event_signups s WHERE s.event_id = e.id "
                                     "AND s.role_idx >= 0) AS signed FROM events e WHERE guild_id = ? AND "
                                     "status = 'cancelled' AND start_ts >= ? ORDER BY start_ts DESC LIMIT 40", (gid, since)):
            cancelled.append({"id": ev["id"], "title": ev["title"], "start_ts": ev["start_ts"], "players": ev["signed"]})
        history = []
        for sp in await self.db._all(
                "SELECT s.*, e.title, e.start_ts FROM event_splits s JOIN events e ON e.id = s.event_id "
                "WHERE e.guild_id = ? AND s.status IN ('paid', 'pending', 'undone') ORDER BY s.id DESC LIMIT 100", (gid,)):
            pays = await self.db._all("SELECT user_id, name, amount, concept FROM event_payouts WHERE split_id = ? "
                                      "ORDER BY concept != 'Parte', name", (sp["id"],))
            donated = {r["user_id"]: r["amount"] for r in await self.db._all(
                "SELECT user_id, amount FROM split_donations WHERE split_id = ?", (sp["id"],))}
            people: dict[int, dict] = {}
            for p in pays:
                if p["user_id"] != self.bot.user.id:
                    x = people.setdefault(p["user_id"], {"user_id": str(p["user_id"]), "name": p["name"], "amount": 0})
                    x["amount"] += p["amount"]
            for uid, x in people.items():
                x["donated"] = donated.get(uid, 0)
            history.append({"donors": sorted(people.values(), key=lambda x: x["name"].lower()),
                            "id": sp["id"], "event_id": sp["event_id"], "title": sp["title"], "start_ts": sp["start_ts"],
                            "created_at": int(sp["created_at"]), "bags": sp["bags"], "items": sp["items"],
                            "net": sp["total"], "per": sp["per_player"], "leftover": sp["leftover"],
                            "status": sp["status"], "undone_at": int(sp["undone_at"] or 0),
                            "credit_at": int(sp["credit_at"] or 0), "credited_at": int(sp["credited_at"] or 0),
                            "paid": sum(p["amount"] for p in pays),
                            "discounts": json.loads(sp["discounts"] or "[]"),
                            "payouts": [{**p, "user_id": str(p["user_id"])} for p in pays],
                            "detail": self._split_detail(sp, pays),
                            "by": (lambda m: m.display_name if m else "?")(member.guild.get_member(sp["created_by"])),
                            "players": sum(1 for p in pays if p["concept"] == "Parte"),
                            "message_url": f"https://discord.com/channels/{gid}/{sp['message_channel']}/{sp['message_id']}"
                            if sp["message_id"] and sp["message_channel"] else None})
        return web.json_response({"discounts": await self.split_cog.get_discounts(gid), "events": events,
                                  "cancelled": cancelled, "history": history})

    async def split_discounts(self, request: web.Request):
        member = await self.owner(request)
        items = (await self.body(request)).get("discounts") or []
        if not isinstance(items, list) or len(items) > 10:
            raise BadRequest("Como mucho 10 descuentos.")
        out = []
        for d in items:
            name = str(d.get("name") or "").strip()
            if not 1 <= len(name) <= 40:
                raise BadRequest("Cada descuento necesita un nombre (1 a 40 caracteres).")
            try:
                pct = round(float(d.get("percent")), 2)
            except (TypeError, ValueError):
                raise BadRequest(f"{name}: pon un porcentaje.")
            if not 0 < pct <= 100:
                raise BadRequest(f"{name}: el porcentaje va de 0 a 100.")
            on = d.get("on")
            if on not in ("items", "bags", "total"):
                raise BadRequest(f"{name}: elige si se aplica a items, bolsas o al total.")
            out.append({"name": name, "percent": pct, "on": on})
        await self.split_cog.set_discounts(member.guild.id, out)
        log.info("Descuentos del split cambiados por %s: %s", member, out)
        return web.json_response({"discounts": out})

    async def split_event(self, request: web.Request) -> tuple[discord.Member, dict]:
        """El evento del reparto. Solo el dueño del servidor puede repartir."""
        member = await self.owner(request)
        ev = await self.db.get_event(int(request.match_info["id"]))
        if not ev or ev["guild_id"] != member.guild.id:
            raise web.HTTPNotFound(text=json.dumps({"error": "Ese evento no existe."}), content_type="application/json")
        return member, ev

    async def split_new(self, request: web.Request):
        """«Añadir split»: crea una actividad ya terminada, sin anuncio ni apuntados, para repartir algo que no salió
        de un evento (un gankeo, por ejemplo). Los jugadores y las cantidades se ponen después en su página de split."""
        member = await self.owner(request)
        data = await self.body(request)
        title = _str(data, "title", 1, 100, "Título")
        start_ts = self._start(data)
        if start_ts > time.time() + 300:
            raise BadRequest("La fecha no puede ser futura: es para repartir algo que ya se hizo.")
        cur = await self.db.conn.execute(
            "INSERT INTO events (guild_id, title, description, channel_id, creator_id, start_ts, mention, roles, color, "
            "status, created_at) VALUES (?, ?, '', ?, ?, ?, '[]', '[]', 0, 'closed', ?)",
            (member.guild.id, title, config.NEW_SPLIT_CHANNEL_ID, member.id, start_ts, int(time.time())))
        await self.db.conn.commit()
        log.info("Split añadido a mano por %s: «%s» (evento %s)", member, title, cur.lastrowid)
        return web.json_response({"id": cur.lastrowid})

    async def split_page(self, request: web.Request):
        member, ev = await self.split_event(request)
        creator = await self.cog.member(ev["creator_id"])
        done = await self.db.split_of(ev["id"])
        return web.json_response({
            "id": ev["id"], "title": ev["title"], "start_ts": ev["start_ts"], "status": ev["status"],
            "creator": creator.display_name if creator else "Creador", "split": bool(done), "skip": bool(ev["split_skip"]),
            "no_split": bool(ev["no_split"]), "discounts": await self.split_cog.get_discounts(member.guild.id),
            "announce_in": await self.split_cog.destination_name(ev),
            "members": sorted(({"user_id": str(m.id), "name": m.display_name} for m in member.guild.members if not m.bot),
                              key=lambda m: m["name"].lower()),
            "players": [{"user_id": str(p["user_id"]), "name": p["name"], "role": p["role_name"]}
                        for p in await self.db.roster(ev["id"])],
            "prefill": None if done else await self._split_prefill(ev),
        })

    async def _split_prefill(self, ev: dict) -> dict | None:
        """Lo último que se rellenó en un reparto cancelado/deshecho de este evento, para modificarlo sin empezar
        de cero. Los antiguos (sin «request» guardado) se reconstruyen con lo que hay: cantidades, comprador y jugadores."""
        sp = await self.db._one("SELECT * FROM event_splits WHERE event_id = ? AND status = 'undone' ORDER BY id DESC "
                                "LIMIT 1", (ev["id"],))
        if not sp:
            return None
        out = {"split_id": sp["id"]}
        if sp["request"]:
            return {**out, **json.loads(sp["request"])}
        paid = {str(p["user_id"]) for p in await self.db._all(
            "SELECT user_id FROM event_payouts WHERE split_id = ? AND concept = 'Parte'", (sp["id"],))}
        roster = {str(p["user_id"]) for p in await self.db.roster(ev["id"])}
        return {**out, "bags": str(sp["bags"] or ""), "items": str(sp["items"] or ""),
                "buyer": str(sp["buyer_id"]) if sp["buyer_id"] else "guild",
                "discounts": [d["name"] for d in json.loads(sp["discounts"] or "[]")],
                "exclude": sorted(roster - paid), "add": sorted(paid - roster),
                "extras": [{"name": x["name"], "value": str(x.get("unit") or x["value"]), "qty": x.get("qty") or 1,
                            "to": x.get("to") or "creator"}
                           for x in json.loads(sp["extras"] or "[]") if x.get("kind") != "bonus" and x.get("name")],
                "bonus": [{"to": x["to"], "percent": x["percent"]}
                          for x in json.loads(sp["extras"] or "[]") if x.get("kind") == "bonus"]}

    async def _split_calc(self, request: web.Request):
        member, ev = await self.split_event(request)
        if ev["status"] != "closed":
            raise BadRequest("Ese evento todavía no ha terminado (o está cancelado).")
        if ev["split_skip"]:
            raise BadRequest("Ese evento está marcado como «no se hizo». Recupéralo en la pestaña Splits para repartirlo.")
        if ev["no_split"]:
            raise BadRequest("Ese evento está marcado como «sin split». Recupéralo en la pestaña Splits para repartirlo.")
        if await self.db.split_of(ev["id"]):
            raise BadRequest("Ese evento ya se repartió.")
        try:
            s = await self.split_cog.build(ev, await self.body(request))
        except ValueError as e:
            raise BadRequest(str(e))
        return member, ev, s

    @staticmethod
    def _split_detail(sp, pays: list) -> dict | None:
        """El desglose de un reparto guardado, con la misma forma que la vista previa (para pintarlo igual)."""
        if sp["bags"] is None:
            return None  # repartos antiguos: no se guardaba el bruto
        extras_in = json.loads(sp["extras"] or "[]")
        fixed = [x for x in extras_in if x.get("kind", "fixed") == "fixed"]
        bonus_pct = {}
        for p in pays:
            if p["concept"].startswith("Extra "):
                bonus_pct[p["name"]] = p
        extras = []
        for x in fixed:
            p = next((p for p in pays if p["concept"] == x["name"]), None)
            label = f"{x['name']} ({x['unit']:,} × {x['qty']})".replace(",", ".") if (x.get("qty") or 1) > 1 else x["name"]
            extras.append({"label": label, "amount": x["value"], "who": p["name"] if p else "?"})
        net = sp["total"]
        return {
            "gross": {"bags": sp["bags"], "items": sp["items"], "gross": sp["bags"] + sp["items"],
                      "discounts": json.loads(sp["discounts"] or "[]")},
            "net": net, "pot": net - sum(x["amount"] for x in extras), "per": sp["per_player"],
            "leftover": sp["leftover"], "extras": extras,
            "bonus": [{"name": n, "percent": float(p["concept"][6:].rstrip(" %").replace(",", ".") or 0),
                       "amount": p["amount"]} for n, p in bonus_pct.items()],
            "payouts": [{**p, "user_id": str(p["user_id"])} for p in pays],
            "buyer": sp["buyer_name"], "to_guild": sum(p["amount"] for p in pays if p["concept"] == "Descuentos"),
        }

    def _split_out(self, s: dict) -> dict:
        return {"gross": s["gross"], "net": s["total"], "pot": s["pot"], "per": s["per"], "leftover": s["leftover"],
                "extras": [{"label": l, "amount": a, "who": w} for l, a, w in s["extras"]],
                "bonus": [{"name": n, "percent": p, "amount": a} for n, p, a in s["bonus"]],
                "payouts": [{**p, "user_id": str(p["user_id"])} for p in s["payouts"]],
                "buyer": s["buyer"]["name"], "to_guild": self.split_cog.discount_cut(s)}

    async def split_preview(self, request: web.Request):
        _, _, s = await self._split_calc(request)
        return web.json_response(self._split_out(s))

    async def split_skip(self, request: web.Request):
        """Marca un evento como «no se hizo» (sale de pendientes, de /split y de la asistencia) o lo recupera."""
        member, ev = await self.split_event(request)
        skip = bool((await self.body(request)).get("skip"))
        if skip and await self.db.split_of(ev["id"]):
            raise BadRequest("Ese evento ya está repartido: deshaz el reparto primero desde el registro.")
        await self.db.conn.execute("UPDATE events SET split_skip = ? WHERE id = ?", (int(skip), ev["id"]))
        await self.db.conn.commit()
        log.info("Evento %s %s por %s", ev["id"], "marcado como no hecho" if skip else "recuperado", member)
        return web.json_response({"ok": True, "skip": skip})

    async def split_nosplit(self, request: web.Request):
        """Marca un evento como «sin split»: se hizo (cuenta la asistencia) pero no hay nada que repartir."""
        member, ev = await self.split_event(request)
        on = bool((await self.body(request)).get("on"))
        if on and await self.db.split_of(ev["id"]):
            raise BadRequest("Ese evento ya está repartido: deshaz el reparto primero desde el registro.")
        await self.db.conn.execute("UPDATE events SET no_split = ? WHERE id = ?", (int(on), ev["id"]))
        await self.db.conn.commit()
        log.info("Evento %s %s por %s", ev["id"], "marcado sin split" if on else "vuelve a pendientes", member)
        return web.json_response({"ok": True, "no_split": on})

    async def split_restore(self, request: web.Request):
        """Deshacer la cancelación de un evento (p. ej. se canceló por error y sí se hizo)."""
        member, ev = await self.split_event(request)
        status = await self.cog.restore_event(member, ev["id"], done=bool((await self.body(request)).get("done", True)))  # EventError → 400 (middleware)
        return web.json_response({"ok": True, "status": status})

    async def split_undo(self, request: web.Request):
        member = await self.owner(request)
        try:
            sp = await self.split_cog.undo(int(request.match_info["id"]), member)
        except ValueError as e:
            raise BadRequest(str(e))
        return web.json_response({"ok": True, "event_id": sp["event_id"]})

    async def split_credit(self, request: web.Request):
        """«Abonar ya»: suma a los saldos un reparto pendiente sin esperar al margen de revisión."""
        member = await self.owner(request)
        try:
            done = await self.split_cog.credit(int(request.match_info["id"]), member)
        except ValueError as e:
            raise BadRequest(str(e))
        if not done:
            raise BadRequest("Ese reparto ya no está pendiente.")
        return web.json_response({"ok": True})

    async def split_donate(self, request: web.Request):
        """El dueño marca (o quita) que alguien dona lo que cobró en este reparto al bote del gremio."""
        member = await self.owner(request)
        data = await self.body(request)
        try:
            uid = int(data.get("user_id"))
        except (TypeError, ValueError):
            raise BadRequest("Persona no válida.")
        sid = int(request.match_info["id"])
        try:
            if data.get("undo"):
                await self.split_cog.undonate(sid, uid, member)
            else:
                await self.split_cog.donate(sid, uid, member)
        except ValueError as e:
            raise BadRequest(str(e))
        return web.json_response({"ok": True})

    async def split_pay(self, request: web.Request):
        member, ev, s = await self._split_calc(request)
        try:
            await self.split_cog.pay(ev, s, member)
        except ValueError as e:
            raise BadRequest(str(e))
        return web.json_response({"ok": True, **self._split_out(s)})

    # ------------------------------------------------ tablón (lo ve todo el mundo)

    # ------------------------------------------------ movimientos de dinero (los ve todo el mundo)

    MONEY_KINDS = {  # tipo → etiqueta en la web
        "split": "⚔️ Split", "split_undo": "↩️ Split deshecho", "bank": "🏦 Banco", "donation": "🎁 Donación",
        "donation_undo": "↩️ Donación anulada", "transfer": "🤝 Transferencia", "regear": "🛡️ Reequip", "regear_undo": "↩️ Reequip deshecho",
        "claim": "✅ Balance pagado", "left": "🚪 Salió del servidor", "add": "➕ Dinero añadido",
        "remove": "➖ Dinero quitado",
    }

    @staticmethod
    def money_kind(row: dict, bot_id: int) -> str:
        """El historial guarda solo el motivo en texto: el tipo se saca de él."""
        r = row["reason"]
        if r.startswith("Deshecho reparto"):
            return "split_undo"
        if r.startswith("Donación anulada"):
            return "donation_undo"
        if r.startswith(("Donación de ", "Donación al gremio")):
            return "donation"
        if r.startswith("Reequip deshecho"):
            return "regear_undo"
        if r.startswith("Reequip"):
            return "regear"
        if r.startswith("Reparto evento #") or " · Reparto evento #" in r:
            return "bank" if row["user_id"] == bot_id else "split"
        if r.startswith("Salió del servidor") or r.endswith("(salió del servidor)"):
            return "left"
        if r.startswith(("Dado a ", "Recibido de ")):
            return "transfer"
        if r == "Reclamado":
            return "claim"
        return "add" if row["delta"] >= 0 else "remove"  # /dinero dar|quitar (con o sin motivo)

    async def money_log(self, request: web.Request):
        member = await self.auth(request)
        guild = member.guild
        bot_id = self.bot.user.id
        kind = request.query.get("kind", "")
        q = request.query.get("q", "").strip().lower()
        try:
            limit = min(200, max(1, int(request.query.get("limit", "50"))))
            offset = max(0, int(request.query.get("offset", "0")))
        except ValueError:
            raise BadRequest("Página no válida.")
        rows = await self.db._all("SELECT * FROM money_log WHERE guild_id = ? ORDER BY id DESC", (guild.id,))
        # nombres de quien ya no está en el servidor: lo último que se sabe de él
        known: dict[int, str] = {}
        for sql in ("SELECT user_id, name FROM albion_links", "SELECT user_id, username AS name FROM event_roster",
                    "SELECT user_id, name FROM event_payouts"):
            for r in await self.db._all(sql):
                if r["name"]:
                    known[r["user_id"]] = r["name"]
        people: dict[int, dict] = {}

        def person(uid):
            if uid is None:
                return {"id": None, "name": "Homeless (bot)", "avatar": None}
            if uid not in people:
                m = guild.get_member(uid)
                if uid == bot_id:
                    people[uid] = {"id": str(uid), "name": "Bote del gremio", "avatar": None, "bank": True}
                else:
                    people[uid] = {"id": str(uid), "name": m.display_name if m else known.get(uid, f"Ex miembro ({uid})"),
                                   "avatar": m.display_avatar.url if m else None, "gone": not m}
            return people[uid]

        out = []
        for r in rows:
            k = self.money_kind(r, bot_id)
            if kind and k != kind:
                continue
            who = person(r["user_id"])
            if q and q not in who["name"].lower() and q != str(r["user_id"]):
                continue
            label = self.MONEY_KINDS[k]
            detail = "" if r["reason"] in ("Reclamado", "Añadido", "Quitado") else r["reason"]
            out.append({"id": r["id"], "at": r["at"], "kind": k, "label": label, "detail": detail,
                        "delta": r["delta"], "balance": r["balance"], "user": who, "by": person(r["by_id"])})
        return web.json_response({"total": len(out), "rows": out[offset:offset + limit],
                                  "kinds": [{"id": k, "label": v} for k, v in self.MONEY_KINDS.items()]})

    async def board(self, request: web.Request):
        """Estadísticas del gremio: dinero de las actividades, bote, asistencia… ?days=7|30|0 (0 = todo)."""
        member = await self.auth(request)
        guild = member.guild
        days = request.query.get("days", "30")
        if days not in ("7", "30", "0"):
            raise BadRequest("Periodo no válido.")
        now = int(time.time())
        since = now - int(days) * 86400 if days != "0" else 0
        bot_id = self.bot.user.id
        name = lambda uid, fallback="": (lambda m: m.display_name if m else fallback or "Ex miembro")(guild.get_member(uid))

        splits = await self.db._all(
            "SELECT s.id, s.total, s.bags, s.items, s.created_at, e.id AS event_id, e.title, e.start_ts, "
            "  (SELECT COUNT(*) FROM event_payouts p WHERE p.split_id = s.id AND p.concept = 'Parte') AS players "
            "FROM event_splits s JOIN events e ON e.id = s.event_id "
            "WHERE e.guild_id = ? AND s.status = 'paid' AND e.start_ts >= ? ORDER BY e.start_ts DESC",
            (guild.id, since))
        gross = sum((x["bags"] or 0) + (x["items"] or 0) for x in splits)
        paid = await self.db._one(
            "SELECT COALESCE(SUM(p.amount), 0) AS a FROM event_payouts p JOIN event_splits s ON s.id = p.split_id "
            "JOIN events e ON e.id = s.event_id WHERE e.guild_id = ? AND s.status = 'paid' AND e.start_ts >= ? "
            "AND p.user_id != ?", (guild.id, since, bot_id))
        to_bank = await self.db._one(
            "SELECT COALESCE(SUM(p.amount), 0) AS a FROM event_payouts p JOIN event_splits s ON s.id = p.split_id "
            "JOIN events e ON e.id = s.event_id WHERE e.guild_id = ? AND s.status = 'paid' AND e.start_ts >= ? "
            "AND p.user_id = ?", (guild.id, since, bot_id))
        acts = await self.db._all(
            "SELECT e.id, e.title, e.start_ts, c.name AS content, c.emoji, "
            "  (SELECT COUNT(*) FROM event_roster r WHERE r.event_id = e.id AND r.role_idx >= 0) AS people "
            "FROM events e LEFT JOIN event_templates t ON t.id = e.template_id "
            "LEFT JOIN event_contents c ON c.id = t.content_id "
            "WHERE e.guild_id = ? AND e.status = 'closed' AND e.split_skip = 0 AND e.start_ts >= ?", (guild.id, since))
        by_content: dict[str, dict] = {}
        for a in acts:
            key = a["content"] or "Sin contenido"
            c = by_content.setdefault(key, {"name": key, "emoji": a["emoji"] or "", "count": 0, "people": 0})
            c["count"] += 1
            c["people"] += a["people"]
        earned = {r["user_id"]: r["a"] for r in await self.db._all(
            "SELECT p.user_id, SUM(p.amount) AS a FROM event_payouts p JOIN event_splits s ON s.id = p.split_id "
            "JOIN events e ON e.id = s.event_id WHERE e.guild_id = ? AND s.status = 'paid' AND e.start_ts >= ? "
            "AND p.user_id != ? GROUP BY p.user_id", (guild.id, since, bot_id))}
        attendance = await self.db._all(
            "SELECT r.user_id, MAX(r.name) AS name, COUNT(*) AS n FROM event_roster r JOIN events e ON e.id = r.event_id "
            "WHERE e.guild_id = ? AND e.status = 'closed' AND e.split_skip = 0 AND r.role_idx >= 0 AND e.start_ts >= ? "
            "GROUP BY r.user_id ORDER BY n DESC", (guild.id, since))
        players = [{"name": name(r["user_id"], r["name"]), "activities": r["n"], "earned": earned.get(r["user_id"], 0)}
                   for r in attendance][:25]
        regears = await self.db._one(
            "SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS a FROM regears WHERE guild_id = ? AND status = 'paid' "
            "AND at >= ?", (guild.id, since))
        donors = await self.db._all(
            "SELECT d.user_id, SUM(d.amount) AS a, COUNT(*) AS n FROM split_donations d "
            "JOIN event_splits s ON s.id = d.split_id JOIN events e ON e.id = s.event_id "
            "WHERE e.guild_id = ? AND d.at >= ? GROUP BY d.user_id ORDER BY a DESC LIMIT 10", (guild.id, since))
        bank = await self.db._one("SELECT amount FROM balances WHERE guild_id = ? AND user_id = ?", (guild.id, bot_id))

        # dinero por día (o por mes si es «todo»)
        by_month = days == "0"
        series: dict[str, int] = {}
        for x in splits:
            d = datetime.fromtimestamp(x["start_ts"], ZoneInfo(config.TIMEZONE))
            k = d.strftime("%Y-%m" if by_month else "%Y-%m-%d")
            series[k] = series.get(k, 0) + (x["bags"] or 0) + (x["items"] or 0)
        if not by_month:
            series = {(datetime.fromtimestamp(now, ZoneInfo(config.TIMEZONE)) - timedelta(days=i)).strftime("%Y-%m-%d"): 0
                      for i in range(int(days) - 1, -1, -1)} | series
        return web.json_response({
            "bank": bank["amount"] if bank else 0, "gross": gross, "paid": paid["a"], "to_bank": to_bank["a"],
            "splits": len(splits), "activities": len(acts), "attendance": sum(a["people"] for a in acts),
            "regears": {"count": regears["n"], "amount": regears["a"]},
            "donations": [{"name": name(r["user_id"]), "amount": r["a"], "count": r["n"]} for r in donors],
            "contents": sorted(by_content.values(), key=lambda c: -c["count"]),
            "players": players, "by_month": by_month,
            "series": [{"key": k, "value": v} for k, v in sorted(series.items())],
            "recent": [{"title": x["title"], "start_ts": x["start_ts"], "gross": (x["bags"] or 0) + (x["items"] or 0),
                        "net": x["total"], "players": x["players"]} for x in splits[:10]],
        })

    # ------------------------------------------------ reequips (solo el dueño)

    @property
    def regear_cog(self):
        return self.bot.get_cog("Regear")

    async def regear_list(self, request: web.Request):
        member = await self.owner(request)
        return web.json_response(await self.regear_cog.overview(member.guild))

    async def regear_value(self, request: web.Request):
        member = await self.owner(request)
        kid = int(request.match_info["id"])
        if not await self.regear_cog.deaths(member.guild.id, kid):
            raise BadRequest("Esa muerte no está en ninguna actividad.")
        try:
            items = await self.regear_cog.valuation(kid)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise BadRequest("La API de Albion no responde ahora mismo. Prueba en un rato.")
        return web.json_response({"items": items})

    async def regear_pay(self, request: web.Request):
        member = await self.owner(request)
        data = await self.body(request)
        try:
            amount = int(data.get("amount") or 0)
        except (TypeError, ValueError):
            raise BadRequest("Cantidad no válida.")
        items = [str(x)[:60] for x in (data.get("items") or []) if isinstance(x, str)]
        try:
            out = await self.regear_cog.pay(member.guild, member, int(request.match_info["id"]), amount, items)
        except ValueError as e:
            raise BadRequest(str(e))
        return web.json_response(out)

    async def regear_reject(self, request: web.Request):
        member = await self.owner(request)
        try:
            await self.regear_cog.reject(member.guild, member, int(request.match_info["id"]))
        except ValueError as e:
            raise BadRequest(str(e))
        return web.json_response({"ok": True})

    async def regear_undo(self, request: web.Request):
        member = await self.owner(request)
        try:
            await self.regear_cog.undo(member.guild, member, int(request.match_info["id"]))
        except ValueError as e:
            raise BadRequest(str(e))
        return web.json_response({"ok": True})

    async def kills(self, request: web.Request):
        """Estadísticas de kills y muertes del gremio (lo que ha guardado el kill feed). ?days=7|30|0 (0 = todo)."""
        await self.auth(request)
        days = request.query.get("days", "7")
        if days not in ("7", "30", "0"):
            raise BadRequest("Periodo no válido.")
        until = int(time.time())
        first = await self.db._one("SELECT MIN(ts) AS ts FROM kill_events")
        first_kill = await self.db._one("SELECT MIN(ts) AS ts FROM kill_events WHERE is_kill = 1")
        since = until - int(days) * 86400 if days != "0" else int(first["ts"] or until)
        rows = await self.db._all("SELECT * FROM kill_events WHERE ts >= ? ORDER BY ts", (since,))
        out = killstats.compute(rows, since, until, config.TIMEZONE, first_kill["ts"])
        feed = self.bot.get_cog("KillFeed")
        names = await feed.item_names({w["family"] for w in out["weapons"]}) if feed else {}
        for w in out["weapons"]:
            w["name"] = names.get(w["family"]) or w["family"]
            w.pop("item")
        return web.json_response(out)

    async def event_cancel(self, request: web.Request):
        member = await self.auth(request)
        await self.cog.cancel_event(member, int(request.match_info["id"]))
        return web.json_response({"ok": True})

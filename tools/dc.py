#!/usr/bin/env python3
"""Gestión del servidor de Discord vía la API REST, usando el token del bot (.env).

El token nunca se imprime. Uso:
  python3 tools/dc.py info                      # resumen: categorías, canales, roles, permisos del bot
  python3 tools/dc.py GET /guilds/{guild}/roles
  python3 tools/dc.py POST /guilds/{guild}/channels '{"name": "logs", "type": 0}'
  python3 tools/dc.py PATCH /channels/123 '{"name": "nuevo"}'
  python3 tools/dc.py DELETE /channels/123
{guild} se reemplaza por GUILD_ID del .env.
"""
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = "https://discord.com/api/v10"
ROOT = Path(__file__).resolve().parent.parent

CHANNEL_TYPES = {0: "texto", 2: "voz", 4: "categoría", 5: "anuncios", 13: "escenario", 15: "foro", 16: "media"}
PERMS = {
    0: "Crear invitaciones", 1: "Expulsar", 2: "Banear", 3: "ADMINISTRADOR", 4: "Gestionar canales",
    5: "Gestionar servidor", 10: "Ver canales", 11: "Enviar mensajes", 13: "Gestionar mensajes",
    14: "Insertar enlaces", 15: "Adjuntar archivos", 16: "Leer historial", 17: "Mencionar @everyone",
    28: "Gestionar roles", 29: "Gestionar webhooks", 30: "Gestionar emojis", 40: "Aislar miembros",
}


def env() -> dict:
    data = {}
    for line in (ROOT / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            data[k.strip()] = v.strip()
    return data


ENV = env()


def call(method: str, path: str, body=None, reason: str | None = None):
    path = path.replace("{guild}", ENV["GUILD_ID"])
    req = urllib.request.Request(API + path, method=method)
    req.add_header("Authorization", "Bot " + ENV["DISCORD_TOKEN"])
    req.add_header("User-Agent", "DiscordBot (local-admin-tool, 1.0)")
    if reason:
        req.add_header("X-Audit-Log-Reason", urllib.parse.quote(reason))
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, data) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        sys.exit(f"Error {e.code}: {e.read().decode()}")


def perm_names(bits: int) -> str:
    if bits & (1 << 3):
        return "ADMINISTRADOR (todos)"
    return ", ".join(name for bit, name in PERMS.items() if bits & (1 << bit)) or "ninguno relevante"


def info() -> None:
    guild = call("GET", "/guilds/{guild}?with_counts=true")
    roles = sorted(call("GET", "/guilds/{guild}/roles"), key=lambda r: -r["position"])
    channels = call("GET", "/guilds/{guild}/channels")
    me = call("GET", "/users/@me")
    member = call("GET", f"/guilds/{{guild}}/members/{me['id']}")

    print(f"Servidor: {guild['name']} ({guild['id']}) · ~{guild.get('approximate_member_count')} miembros")
    print("\nRoles (de arriba a abajo):")
    for r in roles:
        mark = "  ← rol del bot" if r["id"] in member["roles"] else ""
        managed = " [integración]" if r.get("managed") else ""
        print(f"  {r['position']:>3}  {r['name']}{managed}  ({r['id']}){mark}")

    bot_bits = 0
    for r in roles:
        if r["id"] in member["roles"] or r["id"] == guild["id"]:
            bot_bits |= int(r["permissions"])
    print(f"\nPermisos del bot: {perm_names(bot_bits)}")

    print("\nCanales:")
    cats = sorted((c for c in channels if c["type"] == 4), key=lambda c: c["position"])
    def show(parent):
        for c in sorted((c for c in channels if c.get("parent_id") == parent and c["type"] != 4),
                        key=lambda c: c["position"]):
            print(f"    {'#' if c['type'] in (0, 5) else '·'} {c['name']}  [{CHANNEL_TYPES.get(c['type'], c['type'])}]  ({c['id']})")
    show(None)
    for cat in cats:
        print(f"  ▸ {cat['name']}  ({cat['id']})")
        show(cat["id"])


def main() -> None:
    args = sys.argv[1:]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
    elif args[0] == "info":
        info()
    else:
        method, path = args[0].upper(), args[1]
        body = json.loads(args[2]) if len(args) > 2 else None
        print(json.dumps(call(method, path, body, reason="Gestión vía tools/dc.py"), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    import urllib.parse  # noqa: E402  (usado en X-Audit-Log-Reason)
    main()

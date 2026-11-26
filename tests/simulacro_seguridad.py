"""Simulacro de raid, spam y borrado masivo contra cogs/security.py, sin Discord (objetos falsos).

Uso (desde la raíz del repo): docker run --rm -e PYTHONPATH=/w -v "$PWD":/w -w /w discord-bot-test python tests/simulacro_seguridad.py
"""
import asyncio, os, sys, time, types
from datetime import datetime, timedelta, timezone

os.environ.setdefault("DISCORD_TOKEN", "x")
import discord
from bot.cogs import security as sec

LOG = []


class FakeDB:
    def __init__(self): self.kv = {}
    class _C:
        def __init__(s, db): s.db = db
        async def executescript(s, q): pass
        async def commit(s): pass
        async def execute(s, q, p=()):
            if q.startswith("INSERT OR REPLACE INTO security_state"): s.db.kv[p[0]] = p[1]
    @property
    def conn(self): return FakeDB._C(self)
    async def _one(self, q, p=()):
        k = p[0] if p else "raid_until"
        return {"value": self.kv[k]} if k in self.kv else None


class Perms:
    def __init__(self, admin=False): self.administrator = admin; self.manage_messages = admin


class Role:
    def __init__(self, rid, name, pos): self.id, self.name, self.position, self.managed = rid, name, pos, False
    def is_default(self): return self.id == 0
    def __lt__(self, o): return self.position < o.position
    @property
    def mention(self): return f"@{self.name}"


class Guild:
    def __init__(self):
        self.id, self.owner_id, self.verification_level, self.name = 1, 999, discord.VerificationLevel.medium, "Los Vagabundos"
        self.me = types.SimpleNamespace(top_role=Role(9, "BOTS", 10))
        self.members = {}
    async def edit(self, verification_level=None, reason=None):
        LOG.append(f"servidor: verificación {self.verification_level.name} → {verification_level.name}")
        self.verification_level = verification_level
    def get_member(self, uid): return self.members.get(uid)


class Member:
    def __init__(self, guild, uid, age_days, roles=(), admin=False):
        self.guild, self.id, self.bot = guild, uid, False
        self.created_at = datetime.now(timezone.utc) - timedelta(days=age_days)
        self.guild_permissions = Perms(admin)
        self.roles = [Role(0, "@everyone", 0), *roles]
        self.mention = f"<@{uid}>"
        guild.members[uid] = self
    def __str__(self): return f"user{self.id}"
    def get_role(self, rid): return next((r for r in self.roles if r.id == rid), None)
    async def send(self, *a, **k): pass
    async def kick(self, reason=None): LOG.append(f"EXPULSADO user{self.id} ({reason})")
    async def timeout(self, length, reason=None): LOG.append(f"AISLADO user{self.id} {length} ({reason})")
    async def remove_roles(self, *roles, reason=None):
        LOG.append(f"ROLES QUITADOS a user{self.id}: {[r.name for r in roles]} ({reason})")


class Msg:
    def __init__(self, author, content, mentions=0):
        self.author, self.content, self.guild, self.webhook_id = author, content, author.guild, None
        self.raw_mentions, self.raw_role_mentions = list(range(mentions)), []
        self.channel = types.SimpleNamespace(mention="#chat-general")
    async def delete(self): LOG.append(f"  mensaje borrado de user{self.author.id}: {self.content[:25]!r}")


async def main():
    guild = Guild()
    bot = types.SimpleNamespace(db=FakeDB(), guilds=[guild], get_guild=lambda i: guild,
                                get_channel=lambda i: None, user=types.SimpleNamespace(id=1))
    cog = sec.Security(bot)

    async def alert(title, description, color=0, ping_owner=False, fields=None):
        LOG.append(f"AVISO {'(menciona al dueño) ' if ping_owner else ''}{title}: {description.splitlines()[0]}")
    cog.alert = alert

    print("=== 1. RAID: 12 cuentas entran en pocos segundos (8 recién creadas, 4 antiguas)")
    for i in range(12):
        await cog.on_member_join(Member(guild, 100 + i, age_days=0.2 if i % 3 else 400))
    print("\n".join(LOG)); LOG.clear()
    print(f"-> modo raid activo: {cog.raid}, expulsadas: {cog.raid_kicked}")

    print("\n=== 2. Fin del raid (simulo que pasan los 15 min)")
    cog.raid_until = time.time() - 1
    await cog.raid_check.coro(cog)
    print("\n".join(LOG)); LOG.clear()

    print("\n=== 3. SPAM: un miembro con rol manda 6 mensajes en 1 s")
    miembro = Role(1404542735284965437, "MIEMBRO", 6)
    spammer = Member(guild, 200, 300, roles=[miembro])
    for i in range(6):
        await cog.on_message(Msg(spammer, f"COMPRA ORO BARATO {i}"))
    print("\n".join(LOG)); LOG.clear()

    print("\n=== 4. SPAM repetido: el mismo enlace 4 veces (cuenta robada) y reincide")
    robado = Member(guild, 201, 900, roles=[miembro])
    for _ in range(2):
        for _ in range(4):
            await cog.on_message(Msg(robado, "free nitro https://disc0rd-gift.xyz"))
            await asyncio.sleep(0.01)
    print("\n".join(LOG)); LOG.clear()

    print("\n=== 5. Menciones masivas y una invitación de alguien sin rol")
    sinrol = Member(guild, 202, 30)
    await cog.on_message(Msg(sinrol, "@a @b @c @d @e @f @g", mentions=7))
    otro = Member(guild, 203, 30)
    await cog.on_message(Msg(otro, "entrad a mi server discord.gg/abc123"))
    print("\n".join(LOG)); LOG.clear()

    print("\n=== 6. Un administrador escribe rápido (no debe saltar)")
    admin = Member(guild, 204, 900, roles=[miembro], admin=True)
    for i in range(10):
        await cog.on_message(Msg(admin, "ok"))
    print("\n".join(LOG) or "(nada: correcto)"); LOG.clear()

    print("\n=== 7. NUKE: un GM con la cuenta robada borra 3 canales en segundos")
    gm = Member(guild, 300, 900, roles=[Role(5, "GM", 9), miembro], admin=True)
    A = discord.AuditLogAction
    for n in ("general", "anuncios", "content"):
        entry = types.SimpleNamespace(guild=guild, user=gm, user_id=gm.id, action=A.channel_delete,
                                      before=types.SimpleNamespace(name=n), after=None, target=None)
        await cog.on_audit_log_entry_create(entry)
    print("\n".join(LOG)); LOG.clear()

    print("\n=== 8. El dueño borra 4 canales (no debe quitarle nada)")
    owner = Member(guild, 999, 900, admin=True)
    for n in range(4):
        entry = types.SimpleNamespace(guild=guild, user=owner, user_id=999, action=A.channel_delete,
                                      before=types.SimpleNamespace(name=f"c{n}"), after=None, target=None)
        await cog.on_audit_log_entry_create(entry)
    print("\n".join(l for l in LOG if "QUITADOS" in l or "ataque" in l) or "(sin castigo: correcto)"); LOG.clear()


try:
    asyncio.run(main())
except Exception:
    import traceback; traceback.print_exc()
finally:
    sys.stdout.flush()
    os._exit(0)

"""Simulacro de cogs/splitthreads.py: detección por voz de que una actividad se hizo, sin Discord.

Uso (desde la raíz del repo): docker run --rm -e PYTHONPATH=/w -v "$PWD":/w -w /w discord-bot-test python tests/simulacro_hilos_split.py
"""
import asyncio, json, os, sys, tempfile, time, types

os.environ.setdefault("DISCORD_TOKEN", "x")
from bot.db import Database
from bot.cogs import splitthreads as st


class VC:
    def __init__(self, cid, ids): self.id, self.members = cid, [types.SimpleNamespace(id=i, bot=False) for i in ids]


async def main():
    tmp = tempfile.mkdtemp()
    db = Database(os.path.join(tmp, "t.db"))
    await db.connect()
    now = int(time.time())
    await db.conn.execute("INSERT INTO events (id, guild_id, title, channel_id, creator_id, start_ts, mention, roles, "
                          "color, status, created_at) VALUES (1, 7, 'ESTATICA FAST', 1, 1, ?, '[]', '[]', 0, 'closed', 0)",
                          (now - 600,))
    for uid in (11, 12, 13, 14, 15):
        await db.conn.execute("INSERT INTO event_roster (event_id, user_id, username, name, role_idx, role_name, "
                              "signed_at) VALUES (1, ?, 'u', 'u', 0, 'DPS', 0)", (uid,))
    await db.conn.commit()
    guild = types.SimpleNamespace(id=7, voice_channels=[], stage_channels=[])
    bot = types.SimpleNamespace(db=db, guilds=[guild], get_guild=lambda i: guild, add_dynamic_items=lambda *a: None)
    cog = st.SplitThreads(bot)
    # columnas nuevas (cog_load sin arrancar el bucle)
    for col, decl in (("voice_minutes", "INTEGER NOT NULL DEFAULT 0"), ("voice_users", "TEXT"),
                      ("voice_channel_seen", "INTEGER"), ("split_post_id", "INTEGER"), ("split_ctrl_id", "INTEGER"),
                      ("split_status_shown", "TEXT"), ("split_thread", "INTEGER")):
        try:
            await db.conn.execute(f"ALTER TABLE events ADD COLUMN {col} {decl}")
        except Exception:
            pass
    await db.conn.commit()
    posted = []

    async def post(ev, roster):
        posted.append((ev["voice_minutes"], sorted(json.loads(ev["voice_users"]))))
        await db.conn.execute("UPDATE events SET split_post_id = 99 WHERE id = 1")
        await db.conn.commit()
    cog.post = post
    st.config.SPLITS_CHANNEL_ID = 1

    # minuto a minuto: (descripción, canales de voz con sus miembros)
    general = lambda ids: VC(500, ids)
    plan = ([("2 de 5 juntos (no basta: hace falta la mitad = 3)", [general([11, 12]), VC(501, [13])])] * 3
            + [("3 de 5 juntos", [general([11, 12, 13])])] * 4
            + [("se cae uno de la llamada (2 de 5)", [general([11, 12])])] * 2
            + [("vuelven: 5 de 5", [general([11, 12, 13, 14, 15])])] * 7)
    for i, (desc, chans) in enumerate(plan, 1):
        guild.voice_channels = chans
        await cog.check_voice()
        ev = await db.get_event(1)
        print(f"min {i:2}: {desc:48} → minutos juntos {ev['voice_minutes']:2}"
              + ("  ⇒ HILO PUBLICADO" if posted and len(posted) == 1 and not getattr(main, "done", False) else ""))
        if posted:
            main.done = True
    print("\nPublicado una sola vez:", len(posted) == 1, "| a los", posted[0][0] if posted else None,
          "min | vistos en voz:", posted[0][1] if posted else None)
    print("Esperado: hilo a los 10 min acumulados (la caída de 2 min no reinicia), con los 5 vistos.")


try:
    asyncio.run(main())
except Exception:
    import traceback; traceback.print_exc()
finally:
    sys.stdout.flush()
    os._exit(0)

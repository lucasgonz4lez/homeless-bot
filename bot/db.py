"""Persistencia en SQLite: configuración de tickets, tipos de ticket y tickets."""
import time
from pathlib import Path

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS ticket_config (
    guild_id       INTEGER PRIMARY KEY,
    category_id    INTEGER,
    staff_role_id  INTEGER,
    log_channel_id INTEGER,
    counter        INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ticket_types (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id    INTEGER NOT NULL,
    name        TEXT    NOT NULL,
    emoji       TEXT,
    description TEXT
);
CREATE TABLE IF NOT EXISTS tickets (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    number     INTEGER NOT NULL,
    channel_id INTEGER NOT NULL UNIQUE,
    owner_id   INTEGER NOT NULL,
    type_id    INTEGER,
    reason     TEXT,
    claimed_by INTEGER,
    status     TEXT    NOT NULL DEFAULT 'open',
    opened_at  REAL    NOT NULL,
    closed_at  REAL,
    closed_by  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_tickets_owner ON tickets (guild_id, owner_id, status);
CREATE TABLE IF NOT EXISTS autodelete (
    channel_id INTEGER PRIMARY KEY,
    guild_id   INTEGER NOT NULL,
    prefix     TEXT    NOT NULL,     -- se borran los mensajes que empiezan por esto
    delay      INTEGER NOT NULL,     -- segundos de espera antes de borrar
    bot_delay  INTEGER NOT NULL DEFAULT 0  -- segundos para borrar mensajes de otros bots (0 = no borrar)
);
CREATE TABLE IF NOT EXISTS welcome_config (
    guild_id           INTEGER PRIMARY KEY,
    channel_id         INTEGER,          -- donde se anuncia la llegada (lo ven los miembros)
    apply_channel_id   INTEGER,          -- canal al que se manda al nuevo (#postulacion)
    dm                 INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS event_templates (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id    INTEGER NOT NULL,
    name        TEXT    NOT NULL,     -- nombre de la plantilla (lo que se elige en la web)
    title       TEXT    NOT NULL,     -- título por defecto del evento
    description TEXT    NOT NULL DEFAULT '',
    channel_id  INTEGER NOT NULL,     -- canal donde se publica el evento
    mention     TEXT    NOT NULL DEFAULT '["everyone"]',  -- JSON: "everyone", "here" o IDs de rol
    roles       TEXT    NOT NULL,     -- JSON: [{"emoji": "...", "name": "...", "max": 0}]  (0 = sin límite)
    color       INTEGER NOT NULL DEFAULT 5793266,
    image_url   TEXT,
    created_by  INTEGER NOT NULL,
    updated_at  REAL    NOT NULL
);
-- Contenidos fijos (Grupales, Estática, Rastreos…): cada uno con sus roles y las builds de cada rol.
CREATE TABLE IF NOT EXISTS event_contents (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    name       TEXT    NOT NULL,
    emoji      TEXT    NOT NULL DEFAULT '',
    roles      TEXT    NOT NULL,     -- JSON: [{"emoji": "...", "name": "...", "builds": ["...", ...]}]
    updated_at REAL    NOT NULL
);
CREATE TABLE IF NOT EXISTS build_requests (   -- builds propuestas por cualquiera; un Organizador las acepta o no
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id    INTEGER NOT NULL,
    content_id  INTEGER NOT NULL,
    role_name   TEXT    NOT NULL,
    build       TEXT    NOT NULL,     -- JSON de la build (como en event_contents)
    user_id     INTEGER NOT NULL,
    user_name   TEXT    NOT NULL,
    status      TEXT    NOT NULL DEFAULT 'pending',   -- pending | accepted | rejected | cancelled
    reason      TEXT,
    created_at  REAL    NOT NULL,
    decided_by  INTEGER,
    decided_at  REAL
);
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id    INTEGER NOT NULL,
    template_id INTEGER,
    title       TEXT    NOT NULL,
    description TEXT    NOT NULL DEFAULT '',
    channel_id  INTEGER NOT NULL,
    message_id  INTEGER,
    creator_id  INTEGER NOT NULL,
    start_ts    INTEGER NOT NULL,     -- epoch UTC en segundos
    mention     TEXT    NOT NULL,
    roles       TEXT    NOT NULL,     -- copia de los roles de la plantilla al crear el evento
    color       INTEGER NOT NULL,
    image_url   TEXT,
    status      TEXT    NOT NULL DEFAULT 'open',  -- open | closed | cancelled
    reminded    INTEGER NOT NULL DEFAULT 0,
    split_skip  INTEGER NOT NULL DEFAULT 0,  -- 1 = no se hizo: fuera de los repartos y de la asistencia
    created_at  REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_status ON events (status, start_ts);
CREATE TABLE IF NOT EXISTS event_signups (
    event_id  INTEGER NOT NULL,
    user_id   INTEGER NOT NULL,
    role_idx  INTEGER NOT NULL,       -- índice en events.roles; -1 = tentativo, -2 = ausente
    name      TEXT    NOT NULL,       -- nombre visible al apuntarse
    signed_at REAL    NOT NULL,
    PRIMARY KEY (event_id, user_id)
);
-- Historial de todo lo que pasa con las inscripciones (para otros bots: asistencia, split, etc.)
CREATE TABLE IF NOT EXISTS event_signup_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id  INTEGER NOT NULL,
    user_id   INTEGER NOT NULL,
    username  TEXT    NOT NULL,       -- usuario de Discord (único)
    name      TEXT    NOT NULL,       -- nombre visible en el servidor
    action    TEXT    NOT NULL,       -- join | change | leave
    role_idx  INTEGER,                -- -1 tentativo, -2 ausente, NULL al desapuntarse
    role_name TEXT,
    at        REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_signup_log_event ON event_signup_log (event_id);
CREATE INDEX IF NOT EXISTS idx_signup_log_user ON event_signup_log (user_id);
-- Lista definitiva de cada evento, guardada al empezar (no cambia después)
CREATE TABLE IF NOT EXISTS event_roster (
    event_id  INTEGER NOT NULL,
    user_id   INTEGER NOT NULL,
    username  TEXT    NOT NULL,
    name      TEXT    NOT NULL,
    role_idx  INTEGER NOT NULL,       -- -1 tentativo, -2 ausente
    role_name TEXT    NOT NULL,
    position  INTEGER,                -- número de inscripción (1, 2, 3…); NULL para tentativo/ausente
    signed_at REAL    NOT NULL,
    PRIMARY KEY (event_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_roster_user ON event_roster (user_id);
-- Repartos (/split) y cada pago hecho en UnbelievaBoat
CREATE TABLE IF NOT EXISTS event_splits (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id    INTEGER NOT NULL,
    total       INTEGER NOT NULL,
    per_player  INTEGER NOT NULL,
    leftover    INTEGER NOT NULL,      -- lo que sobra por redondeo (no se paga)
    created_by  INTEGER NOT NULL,
    status      TEXT    NOT NULL,      -- paid | undone (deshecho) | partial | failed
    created_at  REAL    NOT NULL
);
CREATE TABLE IF NOT EXISTS event_payouts (
    split_id  INTEGER NOT NULL,
    user_id   INTEGER NOT NULL,
    name      TEXT    NOT NULL,
    amount    INTEGER NOT NULL,
    concept   TEXT    NOT NULL,        -- "Parte" o el nombre del coste extra
    ok        INTEGER NOT NULL,        -- 1 si UnbelievaBoat lo ingresó
    error     TEXT
);
CREATE INDEX IF NOT EXISTS idx_payouts_user ON event_payouts (user_id);
"""


# Vista cómoda: quién fue a qué evento, con fecha y rol (sin los eventos marcados como «no se hizo»)
ATTENDANCE_VIEW = """
DROP VIEW IF EXISTS event_attendance;
CREATE VIEW event_attendance AS
    SELECT e.id AS event_id, e.title, e.template_id, e.start_ts, datetime(e.start_ts, 'unixepoch') AS start_utc,
           e.creator_id, r.user_id, r.username, r.name, r.role_name, r.build, r.position
    FROM event_roster r JOIN events e ON e.id = r.event_id
    WHERE r.role_idx >= 0 AND e.status = 'closed' AND e.split_skip = 0;
"""


class Database:
    def __init__(self, path: str):
        self.path = path
        self.conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = await aiosqlite.connect(self.path)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.executescript(SCHEMA)
        await self._migrate()
        await self.conn.commit()

    async def _migrate(self) -> None:
        """Añade columnas nuevas a bases de datos creadas con versiones anteriores."""
        async with self.conn.execute("PRAGMA table_info(autodelete)") as cur:
            cols = {r["name"] for r in await cur.fetchall()}
        if "bot_delay" not in cols:
            await self.conn.execute("ALTER TABLE autodelete ADD COLUMN bot_delay INTEGER NOT NULL DEFAULT 0")
        async with self.conn.execute("PRAGMA table_info(ticket_config)") as cur:
            cols = {r["name"] for r in await cur.fetchall()}
        for col in ("member_role_id", "content_role_id"):  # roles que dan los botones "Aceptar"
            if col not in cols:
                await self.conn.execute(f"ALTER TABLE ticket_config ADD COLUMN {col} INTEGER")
        # Costes extra del /split (coste mapa, cuota caller…): JSON [{"name","kind":"fixed|percent","value","to"}]
        for table in ("event_templates", "events"):
            async with self.conn.execute(f"PRAGMA table_info({table})") as cur:
                cols = {r["name"] for r in await cur.fetchall()}
            if "extras" not in cols:
                await self.conn.execute(f"ALTER TABLE {table} ADD COLUMN extras TEXT NOT NULL DEFAULT '[]'")
            if table == "events" and "split_skip" not in cols:
                await self.conn.execute("ALTER TABLE events ADD COLUMN split_skip INTEGER NOT NULL DEFAULT 0")
        # Contenido de la plantilla y build elegida al apuntarse
        for table, col, decl in (("event_templates", "content_id", "INTEGER"), ("event_signups", "build", "TEXT"),
                                 ("event_roster", "build", "TEXT"), ("event_signup_log", "build", "TEXT"),
                                 ("events", "voice_channel_id", "INTEGER"),
                                 ("events", "no_split", "INTEGER NOT NULL DEFAULT 0"),  # 1 = se hizo pero no se reparte
                                 ("events", "keep_voice", "INTEGER NOT NULL DEFAULT 0"),  # 1 = su canal de voz no se borra solo
                                 ("events", "keep_msg_until", "INTEGER NOT NULL DEFAULT 0")):  # cerrado: sigue en #content hasta
            async with self.conn.execute(f"PRAGMA table_info({table})") as cur:
                if col not in {r["name"] for r in await cur.fetchall()}:
                    await self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        await self.conn.executescript(ATTENDANCE_VIEW)

    async def close(self) -> None:
        if self.conn:
            await self.conn.close()

    async def _one(self, sql: str, params: tuple = ()) -> dict | None:
        async with self.conn.execute(sql, params) as cur:
            row = await cur.fetchone()
        return dict(row) if row else None

    async def _all(self, sql: str, params: tuple = ()) -> list[dict]:
        async with self.conn.execute(sql, params) as cur:
            return [dict(r) for r in await cur.fetchall()]

    # --- configuración ---
    async def get_config(self, guild_id: int) -> dict | None:
        return await self._one("SELECT * FROM ticket_config WHERE guild_id = ?", (guild_id,))

    async def set_config(self, guild_id: int, category_id: int, staff_role_id: int, log_channel_id: int | None) -> None:
        await self.conn.execute(
            "INSERT INTO ticket_config (guild_id, category_id, staff_role_id, log_channel_id) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET category_id = excluded.category_id, "
            "staff_role_id = excluded.staff_role_id, log_channel_id = excluded.log_channel_id",
            (guild_id, category_id, staff_role_id, log_channel_id),
        )
        await self.conn.commit()

    async def set_accept_roles(self, guild_id: int, member_role_id: int, content_role_id: int | None) -> None:
        await self.conn.execute(
            "UPDATE ticket_config SET member_role_id = ?, content_role_id = ? WHERE guild_id = ?",
            (member_role_id, content_role_id, guild_id),
        )
        await self.conn.commit()

    async def next_number(self, guild_id: int) -> int:
        row = await self._one(
            "UPDATE ticket_config SET counter = counter + 1 WHERE guild_id = ? RETURNING counter", (guild_id,)
        )
        await self.conn.commit()
        return row["counter"]

    # --- autoborrado de comandos ---
    async def all_autodelete(self) -> list[dict]:
        return await self._all("SELECT * FROM autodelete")

    async def set_autodelete(self, guild_id: int, channel_id: int, prefix: str, delay: int, bot_delay: int) -> None:
        await self.conn.execute(
            "INSERT INTO autodelete (channel_id, guild_id, prefix, delay, bot_delay) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(channel_id) DO UPDATE SET prefix = excluded.prefix, delay = excluded.delay, "
            "bot_delay = excluded.bot_delay",
            (channel_id, guild_id, prefix, delay, bot_delay),
        )
        await self.conn.commit()

    async def remove_autodelete(self, channel_id: int) -> bool:
        cur = await self.conn.execute("DELETE FROM autodelete WHERE channel_id = ?", (channel_id,))
        await self.conn.commit()
        return cur.rowcount > 0

    # --- bienvenida ---
    async def get_welcome(self, guild_id: int) -> dict | None:
        return await self._one("SELECT * FROM welcome_config WHERE guild_id = ?", (guild_id,))

    async def set_welcome(self, guild_id: int, channel_id: int, apply_channel_id: int | None, dm: bool) -> None:
        await self.conn.execute(
            "INSERT INTO welcome_config (guild_id, channel_id, apply_channel_id, dm) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id, "
            "apply_channel_id = excluded.apply_channel_id, dm = excluded.dm",
            (guild_id, channel_id, apply_channel_id, int(dm)),
        )
        await self.conn.commit()

    # --- tipos de ticket ---
    async def add_type(self, guild_id: int, name: str, emoji: str | None, description: str | None) -> int:
        cur = await self.conn.execute(
            "INSERT INTO ticket_types (guild_id, name, emoji, description) VALUES (?, ?, ?, ?)",
            (guild_id, name, emoji, description),
        )
        await self.conn.commit()
        return cur.lastrowid

    async def remove_type(self, guild_id: int, type_id: int) -> bool:
        cur = await self.conn.execute("DELETE FROM ticket_types WHERE guild_id = ? AND id = ?", (guild_id, type_id))
        await self.conn.commit()
        return cur.rowcount > 0

    async def get_type(self, guild_id: int, type_id: int) -> dict | None:
        return await self._one("SELECT * FROM ticket_types WHERE guild_id = ? AND id = ?", (guild_id, type_id))

    async def list_types(self, guild_id: int) -> list[dict]:
        return await self._all("SELECT * FROM ticket_types WHERE guild_id = ? ORDER BY id", (guild_id,))

    # --- tickets ---
    async def create_ticket(self, guild_id: int, number: int, channel_id: int, owner_id: int,
                            type_id: int | None, reason: str) -> None:
        await self.conn.execute(
            "INSERT INTO tickets (guild_id, number, channel_id, owner_id, type_id, reason, opened_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (guild_id, number, channel_id, owner_id, type_id, reason, time.time()),
        )
        await self.conn.commit()

    async def open_ticket_of(self, guild_id: int, owner_id: int) -> dict | None:
        return await self._one(
            "SELECT * FROM tickets WHERE guild_id = ? AND owner_id = ? AND status = 'open'", (guild_id, owner_id)
        )

    async def ticket_by_channel(self, channel_id: int) -> dict | None:
        return await self._one("SELECT * FROM tickets WHERE channel_id = ?", (channel_id,))


    async def close_ticket(self, channel_id: int, closed_by: int | None) -> bool:
        """Marca el ticket como cerrado. Devuelve False si ya estaba cerrado (evita doble cierre)."""
        cur = await self.conn.execute(
            "UPDATE tickets SET status = 'closed', closed_at = ?, closed_by = ? "
            "WHERE channel_id = ? AND status = 'open'",
            (time.time(), closed_by, channel_id),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    # --- eventos: plantillas ---
    async def list_templates(self, guild_id: int) -> list[dict]:
        return await self._all("SELECT * FROM event_templates WHERE guild_id = ? ORDER BY name COLLATE NOCASE", (guild_id,))

    async def get_template(self, guild_id: int, template_id: int) -> dict | None:
        return await self._one("SELECT * FROM event_templates WHERE guild_id = ? AND id = ?", (guild_id, template_id))

    async def save_template(self, guild_id: int, template_id: int | None, data: dict, user_id: int) -> int:
        cols = ("name", "title", "description", "channel_id", "mention", "roles", "color", "image_url", "extras",
                "content_id")
        vals = tuple(data[c] for c in cols)
        if template_id:
            await self.conn.execute(
                "UPDATE event_templates SET " + ", ".join(f"{c} = ?" for c in cols) + ", updated_at = ? "
                "WHERE guild_id = ? AND id = ?", (*vals, time.time(), guild_id, template_id),
            )
        else:
            cur = await self.conn.execute(
                "INSERT INTO event_templates (guild_id, " + ", ".join(cols) + ", created_by, updated_at) "
                "VALUES (?, " + ", ".join("?" * len(cols)) + ", ?, ?)", (guild_id, *vals, user_id, time.time()),
            )
            template_id = cur.lastrowid
        await self.conn.commit()
        return template_id

    async def list_contents(self, guild_id: int) -> list[dict]:
        return await self._all("SELECT c.*, (SELECT COUNT(*) FROM event_templates t WHERE t.content_id = c.id) AS used "
                               "FROM event_contents c WHERE guild_id = ? ORDER BY name COLLATE NOCASE", (guild_id,))

    async def get_content(self, guild_id: int, content_id: int) -> dict | None:
        return await self._one("SELECT * FROM event_contents WHERE guild_id = ? AND id = ?", (guild_id, content_id))

    async def save_content(self, guild_id: int, content_id: int | None, name: str, emoji: str, roles: str) -> int:
        if content_id:
            await self.conn.execute("UPDATE event_contents SET name = ?, emoji = ?, roles = ?, updated_at = ? "
                                    "WHERE guild_id = ? AND id = ?", (name, emoji, roles, time.time(), guild_id, content_id))
        else:
            cur = await self.conn.execute("INSERT INTO event_contents (guild_id, name, emoji, roles, updated_at) "
                                          "VALUES (?, ?, ?, ?, ?)", (guild_id, name, emoji, roles, time.time()))
            content_id = cur.lastrowid
        await self.conn.commit()
        return content_id

    async def delete_content(self, guild_id: int, content_id: int) -> bool:
        cur = await self.conn.execute("DELETE FROM event_contents WHERE guild_id = ? AND id = ?", (guild_id, content_id))
        await self.conn.commit()
        return cur.rowcount > 0

    async def delete_template(self, guild_id: int, template_id: int) -> bool:
        cur = await self.conn.execute("DELETE FROM event_templates WHERE guild_id = ? AND id = ?", (guild_id, template_id))
        await self.conn.commit()
        return cur.rowcount > 0

    # --- eventos ---
    async def create_event(self, data: dict) -> int:
        cols = ("guild_id", "template_id", "title", "description", "channel_id", "creator_id", "start_ts",
                "mention", "roles", "color", "image_url", "extras")
        cur = await self.conn.execute(
            "INSERT INTO events (" + ", ".join(cols) + ", created_at) VALUES (" + ", ".join("?" * len(cols)) + ", ?)",
            (*(data[c] for c in cols), time.time()),
        )
        await self.conn.commit()
        return cur.lastrowid

    async def get_event(self, event_id: int) -> dict | None:
        return await self._one("SELECT * FROM events WHERE id = ?", (event_id,))

    async def set_event_message(self, event_id: int, message_id: int) -> None:
        await self.conn.execute("UPDATE events SET message_id = ? WHERE id = ?", (message_id, event_id))
        await self.conn.commit()

    async def delete_event(self, event_id: int) -> None:
        await self.conn.execute("DELETE FROM event_signups WHERE event_id = ?", (event_id,))
        await self.conn.execute("DELETE FROM events WHERE id = ?", (event_id,))
        await self.conn.commit()

    async def set_event_status(self, event_id: int, status: str) -> None:
        await self.conn.execute("UPDATE events SET status = ? WHERE id = ?", (status, event_id))
        await self.conn.commit()

    async def mark_reminded(self, event_id: int) -> None:
        await self.conn.execute("UPDATE events SET reminded = 1 WHERE id = ?", (event_id,))
        await self.conn.commit()

    async def upcoming_events(self, guild_id: int, since_ts: int) -> list[dict]:
        return await self._all(
            "SELECT e.*, (SELECT COUNT(*) FROM event_signups s WHERE s.event_id = e.id AND s.role_idx >= 0) AS signed "
            "FROM events e WHERE guild_id = ? AND status != 'cancelled' AND start_ts >= ? ORDER BY start_ts",
            (guild_id, since_ts),
        )

    async def recent_events(self, since_ts: int) -> list[dict]:
        return await self._all("SELECT * FROM events WHERE status != 'cancelled' AND message_id IS NOT NULL "
                               "AND start_ts >= ?", (since_ts,))

    async def open_events(self) -> list[dict]:
        return await self._all("SELECT * FROM events WHERE status = 'open' AND message_id IS NOT NULL")

    async def signups(self, event_id: int) -> list[dict]:
        return await self._all("SELECT * FROM event_signups WHERE event_id = ? ORDER BY signed_at", (event_id,))

    async def set_signup(self, event_id: int, user_id: int, role_idx: int, name: str, build: str | None = None) -> None:
        """Apunta o cambia de rol. Al cambiar de rol se pierde el puesto en la cola (como en Raid-Helper);
        si solo cambia la build dentro del mismo rol, conserva el puesto."""
        await self.conn.execute(
            "INSERT INTO event_signups (event_id, user_id, role_idx, name, signed_at, build) VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(event_id, user_id) DO UPDATE SET name = excluded.name, build = excluded.build, "
            "signed_at = CASE WHEN role_idx = excluded.role_idx THEN signed_at ELSE excluded.signed_at END, "
            "role_idx = excluded.role_idx",
            (event_id, user_id, role_idx, name, time.time(), build),
        )
        await self.conn.commit()

    async def remove_signup(self, event_id: int, user_id: int) -> bool:
        cur = await self.conn.execute("DELETE FROM event_signups WHERE event_id = ? AND user_id = ?", (event_id, user_id))
        await self.conn.commit()
        return cur.rowcount > 0

    async def log_signup(self, event_id: int, user_id: int, username: str, name: str, action: str,
                         role_idx: int | None, role_name: str | None, build: str | None = None) -> None:
        await self.conn.execute(
            "INSERT INTO event_signup_log (event_id, user_id, username, name, action, role_idx, role_name, at, build) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (event_id, user_id, username, name, action, role_idx, role_name, time.time(), build),
        )
        await self.conn.commit()

    async def save_roster(self, event_id: int, rows: list[dict]) -> None:
        """Guarda la lista final del evento (se llama una vez, al cerrar las inscripciones)."""
        await self.conn.execute("DELETE FROM event_roster WHERE event_id = ?", (event_id,))
        await self.conn.executemany(
            "INSERT INTO event_roster (event_id, user_id, username, name, role_idx, role_name, position, signed_at, build) "
            "VALUES (:event_id, :user_id, :username, :name, :role_idx, :role_name, :position, :signed_at, :build)",
            [{**r, "event_id": event_id} for r in rows],
        )
        await self.conn.commit()

    # --- repartos (/split) ---
    async def split_of(self, event_id: int) -> dict | None:
        return await self._one("SELECT * FROM event_splits WHERE event_id = ? AND status NOT IN ('failed', 'undone') "
                               "ORDER BY id DESC LIMIT 1", (event_id,))

    async def roster(self, event_id: int) -> list[dict]:
        return await self._all("SELECT * FROM event_roster WHERE event_id = ? AND role_idx >= 0 ORDER BY position",
                               (event_id,))

    async def splittable_events(self, guild_id: int, since_ts: int) -> list[dict]:
        return await self._all(
            "SELECT e.* FROM events e WHERE e.guild_id = ? AND e.status = 'closed' AND e.split_skip = 0 AND e.no_split = 0 AND e.start_ts >= ? "
            "AND NOT EXISTS (SELECT 1 FROM event_splits s WHERE s.event_id = e.id AND s.status NOT IN ('failed', 'undone')) "
            "ORDER BY e.start_ts DESC LIMIT 25", (guild_id, since_ts))

    async def save_split(self, event_id: int, total: int, per_player: int, leftover: int, created_by: int,
                         status: str, payouts: list[dict]) -> int:
        cur = await self.conn.execute(
            "INSERT INTO event_splits (event_id, total, per_player, leftover, created_by, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)", (event_id, total, per_player, leftover, created_by, status, time.time()))
        sid = cur.lastrowid
        await self.conn.executemany(
            "INSERT INTO event_payouts (split_id, user_id, name, amount, concept, ok, error) "
            "VALUES (:split_id, :user_id, :name, :amount, :concept, :ok, :error)",
            [{**p, "split_id": sid} for p in payouts])
        await self.conn.commit()
        return sid

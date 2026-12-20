import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN", "")
GUILD_ID = int(os.getenv("GUILD_ID") or 0) or None
DB_PATH = os.getenv("DB_PATH", str(Path(__file__).resolve().parent.parent / "data" / "bot.db"))
MEMBERS_INTENT = os.getenv("MEMBERS_INTENT", "1") == "1"  # requiere activar Server Members Intent en el portal

# --- eventos (estilo Raid-Helper) ---
EVENTS_ROLE_ID = int(os.getenv("EVENTS_ROLE_ID") or 0) or None  # quién puede crear/editar plantillas
WEB_PORT = int(os.getenv("WEB_PORT") or 8080)
# URL pública fija de la web; si no hay, se pregunta al túnel rápido de cloudflared.
WEB_PUBLIC_URL = os.getenv("WEB_PUBLIC_URL", "").rstrip("/")
TUNNEL_METRICS_URL = os.getenv("TUNNEL_METRICS_URL", "http://cloudflared:2000/quicktunnel")
# Canales donde se pueden publicar eventos (IDs separados por comas). Vacío = cualquiera donde la persona escriba.
EVENT_CHANNEL_IDS = {int(x) for x in os.getenv("EVENT_CHANNEL_IDS", "").replace(" ", "").split(",") if x}
# Canal de eventos que se mantiene limpio: solo los eventos abiertos, el que empieza antes abajo del todo.
# 0 = sin limpieza (desde v1.7.1 #content es un canal normal; antes era 1526217691147538433).
CONTENT_CHANNEL_ID = int(os.getenv("CONTENT_CHANNEL_ID") or 0)
# Roles a los que avisa cada evento (por defecto Ganker y contenido).
EVENT_MENTION_ROLE_IDS = [int(x) for x in os.getenv("EVENT_MENTION_ROLE_IDS", "1404542735284965437,1567193498208174110")
                          .replace(" ", "").split(",") if x]
TIMEZONE = os.getenv("TIMEZONE", "Europe/Madrid")  # zona de la hora que se escribe en «Cambiar hora»
REMIND_MINUTES = int(os.getenv("EVENT_REMIND_MINUTES") or 15)


# --- economía ---
BACKUP_CHANNEL_ID = int(os.getenv("BACKUP_CHANNEL_ID") or 1584292779033624666)  # copia diaria de la base de datos
KILLS_CHANNEL_ID = int(os.getenv("KILLS_CHANNEL_ID") or 1568087807593939065)  # kills y muertes del gremio
ALBION_GUILD_ID = os.getenv("ALBION_GUILD_ID", "MBlaAbIMTIuvEDZCJbpbQw")  # Los Vagabundos (servidor Europa)
ALBION_API = os.getenv("ALBION_API", "https://gameinfo-ams.albiononline.com/api/gameinfo")
# «Añadir split» de la web: canal de la actividad que se crea (ahí sale el anuncio del reparto). Por defecto #content.
NEW_SPLIT_CHANNEL_ID = int(os.getenv("NEW_SPLIT_CHANNEL_ID") or 1526217691147538433)
SPLITS_CHANNEL_ID = int(os.getenv("SPLITS_CHANNEL_ID") or 0)  # anuncios de los repartos; 0 = en el canal de la actividad (#splits se borró)
BALANCE_CHANNEL_ID = int(os.getenv("BALANCE_CHANNEL_ID") or 1524716891371995187)  # /bal y !bal solo aquí (#balance)
# Roles que deberían estar vinculados con Albion (además de los de EVENT_MENTION_ROLE_IDS); por defecto cooldown.
LINK_ROLE_IDS = [int(x) for x in os.getenv("LINK_ROLE_IDS", "1567563974147313805").replace(" ", "").split(",") if x]
# Rol sin permisos que llevan los que tienen la cuenta vinculada (solo para verlo); 0 = desactivado
LINKED_ROLE_ID = int(os.getenv("LINKED_ROLE_ID") or 1569468978571776012)
# Canal de voz privado por actividad (se crea al avisar): categoría donde se crea
# Bots de música que pueden entrar a los canales de voz privados de las actividades (Jockie Music)
MUSIC_BOT_IDS = [int(x) for x in os.getenv("MUSIC_BOT_IDS", "412347257233604609").replace(" ", "").split(",") if x]
# Roles que VEN los canales de voz de las actividades (sin poder entrar): Ganker, contenido y cooldown
EVENT_VOICE_VIEW_ROLE_IDS = [int(x) for x in os.getenv("EVENT_VOICE_VIEW_ROLE_IDS", "1404542735284965437,1567193498208174110,1567563974147313805")
                             .replace(" ", "").split(",") if x]
EVENT_VOICE_CATEGORY_ID = int(os.getenv("EVENT_VOICE_CATEGORY_ID") or 1234953138583244812)  # 🔊 VOZ

# --- panel de actividad (📊・actividad) ---
ACTIVITY_CHANNEL_ID = int(os.getenv("ACTIVITY_CHANNEL_ID") or 1573128439580463205)  # 0 = desactivado
# Miembros que se analizan: los que tienen alguno de estos roles (Ganker, contenido y cooldown)
ACTIVITY_ROLE_IDS = [int(x) for x in os.getenv("ACTIVITY_ROLE_IDS", "1404542735284965437,1567193498208174110,1567563974147313805")
                     .replace(" ", "").split(",") if x]
# roles del gremio: se quitan solos a quien se va del gremio en Albion (Ganker; contenido no: lo tienen aliados)
GUILD_ROLE_IDS = [int(x) for x in os.getenv("GUILD_ROLE_IDS", "1404542735284965437")
                  .split(",") if x.strip()]
ACTIVITY_BACKFILL_DAYS = int(os.getenv("ACTIVITY_BACKFILL_DAYS") or 60)  # mensajes que se cuentan del historial al instalarlo

# --- canales de voz temporales (cogs/tempvoice.py) ---
# Canal de voz de entrada: al unirse, el bot crea un canal para esa persona. 0 = desactivado
TEMPVOICE_LOBBY_ID = int(os.getenv("TEMPVOICE_LOBBY_ID") or 1575598271630544926)  # ➕ Crear canal

# --- seguridad (cogs/security.py) ---
SECURITY_CHANNEL_ID = int(os.getenv("SECURITY_CHANNEL_ID") or 1575600258409300029)  # 🛡️・seguridad (solo admins)

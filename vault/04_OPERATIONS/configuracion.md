# Configuración (bot/config.py y .env)

`.env` solo en el portátil (y en este PC). **Nunca leerlo ni imprimir el token.** `config.py` trae como valor por defecto los IDs reales del servidor, así que el `.env` solo necesita lo secreto y lo que cambie.

| Variable | Por defecto | Qué |
|---|---|---|
| `DISCORD_TOKEN` | — | Token del bot (rotar con `tools/cambiar-token.sh`) |
| `GUILD_ID` | — | Servidor donde se sincronizan los comandos |
| `MEMBERS_INTENT` | 1 | Intent de miembros (bienvenida, actividad, salidas) |
| `DB_PATH` | `/data/bot.db` (Docker) | Base de datos |
| `EVENTS_ROLE_ID` | (en .env) Organizador 1567955297547321498 | Quién crea plantillas |
| `WEB_PORT` / `WEB_PUBLIC_URL` / `TUNNEL_METRICS_URL` | 8080 / vacío / cloudflared:2000 | Web |
| `EVENT_CHANNEL_IDS` | (en .env) #content | Dónde se pueden publicar actividades |
| `CONTENT_CHANNEL_ID` | 1526217691147538433 | Canal que se mantiene limpio |
| `EVENT_MENTION_ROLE_IDS` | MIEMBRO, contenido | A quién menciona cada actividad |
| `TIMEZONE` | Europe/Madrid | Hora de «Cambiar hora» y copia diaria |
| `EVENT_REMIND_MINUTES` | 15 | Aviso previo |
| `BACKUP_CHANNEL_ID` | 🗄️・copias | Copias |
| `KILLS_CHANNEL_ID` | ☠️・kills | Kill feed |
| `ALBION_GUILD_ID` / `ALBION_API` | Los Vagabundos / gameinfo-ams | Albion |
| `SPLITS_CHANNEL_ID` | 💰・splits | Anuncios de reparto sin hilo |
| `BALANCE_CHANNEL_ID` | ⚖️・balance | Canal del panel fijo de saldos |
| `LINK_ROLE_IDS` | cooldown | Roles que deben vincularse (además de los de mención) |
| `LINKED_ROLE_ID` | 🔗 Vinculado | Marca de vinculado |
| `MUSIC_BOT_IDS` | Jockie | Bots que entran a los canales de actividades |
| `EVENT_VOICE_VIEW_ROLE_IDS` | MIEMBRO, contenido, cooldown | Ven los canales de actividades |
| `EVENT_VOICE_CATEGORY_ID` | 🔊 VOZ | Dónde se crean |
| `ACTIVITY_CHANNEL_ID` / `ACTIVITY_ROLE_IDS` / `ACTIVITY_BACKFILL_DAYS` | 📊・actividad / 3 roles / 60 | Panel de actividad |
| `GUILD_ROLE_IDS` | MIEMBRO | Roles que se quitan al irse del gremio |
| `SECURITY_CHANNEL_ID` | 🛡️・seguridad | Avisos de seguridad |
| `TEMPVOICE_LOBBY_ID` | ➕ Crear canal | Entrada de los canales temporales (0 = desactivado) |

Configuración guardada en la base de datos (no en .env): tickets (`/tickets config|roles`), bienvenida, autoborrar, descuentos globales del split.

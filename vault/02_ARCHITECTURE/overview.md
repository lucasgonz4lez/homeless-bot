# Arquitectura general

```
Discord  ⇄  discord.py (bot/main.py) ── cogs (bot/cogs/*.py)
                    │                         │
                    │                         ├─ SQLite (data/bot.db) vía bot/db.py (aiosqlite, una conexión)
                    │                         └─ APIs de Albion (aiohttp)
                    └─ WebServer (bot/web.py, aiohttp :8080) ── bot/web_static (HTML/JS/CSS)
                                    ▲
             cloudflared (túnel rápido trycloudflare) ── internet
```

## Arranque (`bot/main.py`)
1. `Bot.setup_hook`: conecta la base de datos (`Database.connect` crea tablas y aplica migraciones de columnas).
2. Carga las extensiones de `EXTENSIONS` en orden: general, tickets, welcome, autodelete, **events** (arranca la web), economy, split, backup, killfeed, links, regear, guildwatch, activity, tempvoice, security.
3. Sincroniza los slash commands **solo en el servidor** (`GUILD_ID`, aparecen al momento). Si falla la red, sigue con los ya registrados.
4. `on_app_command_error` traduce errores a mensajes efímeros en español.

## Piezas
| Archivo | Papel |
|---|---|
| `bot/main.py` | Clase `Bot`, intents (message_content, members), lista de cogs, errores |
| `bot/config.py` | Toda la configuración (variables de entorno con valores por defecto del servidor real) → [[04_OPERATIONS/configuracion]] |
| `bot/db.py` | `Database`: esquema base (tickets, eventos, splits), migraciones, helpers `_one/_all` y de eventos → [[02_ARCHITECTURE/base-de-datos]] |
| `bot/web.py` | `WebServer`: sesiones, API REST de la web y lógica de varias páginas → [[02_ARCHITECTURE/web]] |
| `bot/net.py` | `retry()` y `NET_ERRORS`: reintentos por cortes de red (el portátil tenía Wi-Fi malo) |
| `bot/buildimg.py` | Imagen PNG de una build (rejilla de equipo + habilidades), caché de iconos en `data/icons` |
| `bot/weaponemoji.py` | Emojis de aplicación `w_<FAMILIA>` con el icono del arma para los anuncios |
| `bot/killstats.py` | Estadísticas de kills/muertes para la pestaña Kills |
| `bot/cogs/*.py` | Un cog por función → [[03_MODULES/events]] y siguientes |
| `tools/dc.py` | CLI para la API REST de Discord con el token del bot → [[04_OPERATIONS/recetas]] |
| `tools/albion_data.py` | Genera `bot/web_static/albion.json` (objetos y habilidades) desde ao-bin-dumps |
| `tools/cambiar-token.sh` | Valida un token nuevo, lo escribe en `.env` y reinicia |

## Patrones que se repiten
- **Esquema por cog**: cada cog nuevo trae su `SCHEMA` y lo aplica en `cog_load` (no está todo en `db.py`).
- **Botones persistentes** con `DynamicItem` y `custom_id` con datos: `ev:<id>:<acción>`, `ticket:open:<tipo>`, `link:open`, `web:open`, `split:donate:<sid>`, `tv:<acción>` (panel de voz temporal). Sobreviven a reinicios.
- **Bucles** `tasks.loop`: events.tick (30 s), events.tidy_loop (5 min), killfeed.poll (2 min), guildwatch.watch (15 min), activity.beat (1 min) y panel (2 min), split.credit_due (1 min), economy.sweep_left (1 h), backup.daily (04:00 Madrid).
- **Locks**: `Events.lock(eid)` por evento y `_tidy_lock` para #content; `Split._lock` para dinero.
- **Comunicación entre cogs** con `bot.get_cog("Nombre")`: Economy.add (dinero), Tickets.log_event (logs de staff), Split, Events.
- **La web llama al cog**: `WebServer` recibe el cog de eventos y usa sus métodos (`publish`, `edit_event`, `manual_signup`…).
- **Permisos** en tres niveles: dueño del servidor (`owner_id`), Organizador (`EVENTS_ROLE_ID`), resto.

# Homeless · bot de Discord para un gremio de Albion Online

Bot «todo en uno» del servidor de Discord de **Los Vagabundos**, un gremio de Albion Online (servidor Europa). Sustituye a cuatro bots de terceros (tickets, actividades, economía y moderación) por uno propio, adaptado a la forma de jugar del gremio.

**En producción desde noviembre de 2026**, con Docker en un portátil que hace de servidor.

## Qué hace

| Módulo | Qué resuelve |
|---|---|
| **Reclutamiento** | Tickets con canal privado y transcripción al cerrar. Para entrar hay que vincular el personaje de Albion. |
| **Actividades** | Anuncios con botones para apuntarse por rol y build, recordatorio, cierre de inscripciones y canal de voz propio. Se crean desde una **web**. |
| **Botín** | Reparto a partes iguales con descuentos, costes extra y donaciones al bote del gremio. |
| **Economía** | Saldos, bote del gremio e historial de movimientos. |
| **Reequipamiento** | Repone con dinero del bote el equipo de quien muere en una actividad. |
| **Albion** | Kill feed, estadísticas y aviso cuando alguien deja el gremio, con datos de la API del juego. |
| **Comunidad** | Panel de actividad, bienvenida, canales de voz temporales, protección contra raids y spam, y copia diaria de la base de datos. |

## Tecnologías

- **Python 3.13** y **discord.py 2**: slash commands, botones persistentes y tareas periódicas.
- **SQLite** con aiosqlite: cada módulo trae su esquema y sus migraciones se aplican al arrancar.
- **Web propia**: servidor aiohttp con API REST; frontend en HTML, CSS y JavaScript sin framework.
- **Pillow**: genera imágenes de las builds.
- **Docker Compose**: el bot y un túnel de Cloudflare que publica la web.
- **APIs externas**: Discord, Albion Online (gameinfo) y Albion Online Data Project (precios).

## Arquitectura

```
Discord  ⇄  discord.py (bot/main.py) ── cogs (bot/cogs/*.py)
                    │                         │
                    │                         ├─ SQLite (data/bot.db) vía bot/db.py
                    │                         └─ APIs de Albion (aiohttp)
                    └─ WebServer (bot/web.py, aiohttp :8080) ── bot/web_static (HTML/JS/CSS)
                                    ▲
                        túnel de Cloudflare ── internet
```

- Cada función es un **cog** independiente, con su propio esquema de base de datos.
- Los botones guardan sus datos en el `custom_id`, así que **siguen funcionando después de un reinicio**.
- Las operaciones con dinero van protegidas con un lock para evitar condiciones de carrera.
- Los cortes de red se reintentan solos (`bot/net.py`).

## Ponerlo en marcha

1. En el [Discord Developer Portal](https://discord.com/developers/applications), crea una aplicación, copia el token del bot y activa **Message Content Intent** y **Server Members Intent**.
2. Configura y arranca:

   ```bash
   cp .env.example .env        # rellena DISCORD_TOKEN, GUILD_ID y los IDs de canales y roles
   docker compose up -d --build
   docker compose logs -f      # debe decir «Conectado como …»
   ```

El bot está hecho para un servidor concreto: muchos valores por defecto de `bot/config.py` son los del servidor del gremio.

## Pruebas

`tests/` tiene simulacros que ejecutan los módulos sin conectarse a Discord, con objetos falsos. Por ejemplo, `simulacro_seguridad.py` lanza un raid, spam y un borrado masivo contra el módulo de seguridad:

```bash
docker run --rm -e PYTHONPATH=/w -v "$PWD":/w -w /w discord-bot-test python tests/simulacro_seguridad.py
```

## Estructura

```
bot/
  main.py         arranque, carga de módulos y manejo de errores
  config.py       configuración (variables de entorno)
  db.py           base de datos y migraciones
  web.py          servidor web y API REST
  cogs/           un módulo por función (tickets, events, split, economy…)
  web_static/     frontend de la web
tools/            utilidades (API de Discord, datos de Albion, cambio de token)
tests/            simulacros
vault/            documentación técnica (Obsidian): empieza por vault/00_INDEX.md
```

# Homeless — Índice

Bot de Discord propio del servidor **Los Vagabundos** (gremio de Albion Online, servidor Europa). Lleva los tickets de reclutamiento, las actividades estilo Raid-Helper con su web, los repartos de botín (split), la economía interna, los reequips, el kill feed y varios avisos para el staff.

## Estado
En producción desde el 2026-11-05, en el portátil `omarchy-2` (192.168.1.150) con Docker. Este vault se abrió el 2026-11-26 para documentarlo todo antes de una **reestructuración** del proyecto: ver [[07_RESTRUCTURE/observaciones]].

## Stack
- Python 3.13, discord.py 2.x, aiosqlite (SQLite), aiohttp (web), Pillow (imágenes de builds)
- Docker Compose: contenedor `discord-bot` y `discord-bot-tunnel` (cloudflared, túnel rápido)
- Web: HTML, CSS y JavaScript a mano en `bot/web_static/` (sin framework ni build)
- APIs externas: Discord, Albion gameinfo (`gameinfo-ams`), Albion Data Project (precios), render.albiononline.com (iconos)

## Mapa del vault
- Proyecto: [[01_PROJECT/vision]] · [[01_PROJECT/historia]]
- Arquitectura: [[02_ARCHITECTURE/overview]] · [[02_ARCHITECTURE/base-de-datos]] · [[02_ARCHITECTURE/web]] · [[02_ARCHITECTURE/servidor-discord]]
- Módulos: [[03_MODULES/events]] · [[03_MODULES/split]] · [[03_MODULES/splitthreads]] · [[03_MODULES/economy]] · [[03_MODULES/regear]] · [[03_MODULES/tickets]] · [[03_MODULES/links]] · [[03_MODULES/killfeed]] · [[03_MODULES/guildwatch]] · [[03_MODULES/activity]] · [[03_MODULES/tempvoice]] · [[03_MODULES/security]] · [[03_MODULES/backup]] · [[03_MODULES/menores]]
- Operación: [[04_OPERATIONS/despliegue]] · [[04_OPERATIONS/configuracion]] · [[04_OPERATIONS/recetas]] · [[04_OPERATIONS/comandos]]
- Decisiones y reglas: [[05_DECISIONS/reglas-del-dueno]] · [[05_DECISIONS/decisiones]]
- Tareas: [[06_TASKS/pendientes]]
- Reestructuración: [[07_RESTRUCTURE/observaciones]]

## Datos rápidos
| Qué | Valor |
|---|---|
| Servidor (guild) | `1234953138583244810` |
| Bot (Homeless) | `1567130251098722344` |
| Dueño (1lucwalker / Malzahazir) | `570682933040513024` |
| Gremio Albion | `MBlaAbIMTIuvEDZCJbpbQw` |
| Código fuente | `~/Work/discord-bot` (este PC) |
| Producción | `192.168.1.150:~/discord-bot` |
| Base de datos | `data/bot.db` en el portátil |

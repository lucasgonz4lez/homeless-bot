# Kill feed (cogs/killfeed.py + killstats.py)

> **Desactivado desde v1.6.0 (2026-12-20)**: el servidor pasa a comunidad de gankeo. El cog no se carga (ver `EXTENSIONS` en `bot/main.py`) y su canal se borró; los mensajes están en `data/snapshot-canales-borrados-2026-12-20.json`.

- Cada 2 min publica en ☠️・kills las kills y muertes del gremio de Albion (`silent=True`, sin notificación).
- `/events?guildId` solo da **kills**; las **muertes** se piden jugador por jugador (`/players/<id>/deaths`, las 10 últimas). Lista de miembros con caché de 1 h.
- **Siempre con `t=<timestamp>`** (`get(path, fresh=True)`): un nodo de la API servía datos de días atrás (incidente del 15–18/11).
- La primera vuelta solo marca como visto. Solo publica eventos de menos de 3 h y como mucho 15 por vuelta.
- Guarda todo en `kill_events` (no se borra; incluye `battle_id`) y nombres de armas en `item_names`. Es la fuente de la pestaña Kills (`killstats.py`) y de los reequips.
- Solo ve a quien está en el gremio del juego: los del Discord que no están en él no salen.

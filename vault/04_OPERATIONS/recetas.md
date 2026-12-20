# Recetas de operación

Cosas que se hacen a mano a menudo. **Siempre** copia de la base de datos antes de tocar datos:
`ssh 192.168.1.150 'cp ~/discord-bot/data/bot.db ~/discord-bot/data/bot.db.antes-<motivo>'`

## API de Discord con el token del bot (`tools/dc.py`)
```bash
python3 tools/dc.py info                                   # resumen del servidor
python3 tools/dc.py GET "/guilds/{guild}/channels"         # {guild} se sustituye solo
python3 tools/dc.py GET "/guilds/{guild}/members?limit=1000"
python3 tools/dc.py POST "/guilds/{guild}/channels" '{"name":"…","type":0,"parent_id":"…"}'
python3 tools/dc.py PATCH "/guilds/{guild}/channels" '[{"id":"…","position":7}]'   # reordenar
```
- La ruta **empieza por `/`** (sin ella da 404).
- Permisos en overwrites: ver 1024, escribir 2048, historial 65536, conectar 1048576, hablar 2097152. Solo lectura (como #kills): allow 66560, deny 377957124096.
- Borrar canales: solo si el dueño lo pide (y el clasificador de Claude Code puede bloquearlo: dejar que lo haga el bot o el dueño).

## Llamar a la API de la web como el dueño (en el portátil)
> Desde v1.8.0 la web solo acepta al dueño: firma la cookie con su id (`570682933040513024`).

`/tmp/hdr.py` en el portátil (⚠️ en `/tmp`, se pierde; ver [[07_RESTRUCTURE/observaciones]]) firma una cookie de sesión:
```python
from hdr import call
print(call(570682933040513024, "POST", "/api/split/event/65/restore", {"done": True}))
```
```bash
ssh 192.168.1.150 'docker cp /tmp/hdr.py discord-bot:/tmp/ && docker cp /tmp/w.py discord-bot:/tmp/ && \
  docker exec -w /tmp -e PYTHONPATH=/app:/tmp discord-bot python /tmp/w.py'
```
Tras cada reconstrucción del contenedor hay que volver a copiar `hdr.py`.

## Actividades
| Quiero… | Cómo |
|---|---|
| Reabrir una cancelada que sí se hizo | `POST /api/split/event/<id>/restore {"done": true}` (o web → Splits → Cancelados) |
| Reactivar una cancelada futura | `… restore {"done": false}` |
| Empezarla ya | `PUT /api/events/<id> {"start_ts": <ahora>}`; si no está completa, ¡se autocancela! |
| Cambiar la hora / reabrir | botón 🕒 o `PUT /api/events/<id> {"start_ts": …}` |
| Apuntar/quitar a alguien | `/apuntar`, `/desapuntar` o web → Editar → Apuntados |
| Que su canal de voz no se borre | `UPDATE events SET keep_voice = 1 WHERE id = …` |
| Que una cerrada siga en #content | `UPDATE events SET keep_msg_until = <epoch> WHERE id = …` |
| Cancelar | web o `POST /api/events/<id>/cancel` |
| Mandar un MD a los apuntados | `dc.py POST /users/@me/channels {"recipient_id": …}` y luego `POST /channels/<dm>/messages` |

⚠️ No borrar a mano el mensaje de una actividad **abierta**: el bot la da por cancelada.

## Dinero
- Anular donaciones: `POST /api/split/<sid>/donate {"user_id": "…", "undo": true}`.
- Ver movimientos: `GET /api/money?q=<id o nombre>&limit=…`.

## sqlite en el portátil
Dentro de `ssh "…"` usar **comillas simples** en el SQL. Para sacar columnas a variables: `-separator ' '` y `read a b < <(…)`. Si sale `database is locked`, reintentar (el bot está escribiendo).

## Albion API desde fuera
Añadir siempre `?t=<timestamp>` (evita copias viejas). Si da 429, esperar y reintentar.

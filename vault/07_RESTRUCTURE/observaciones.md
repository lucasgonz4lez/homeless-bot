# Reestructuración: observaciones

Lo que se vio al documentar el bot (2026-11-26). Ordenado de más a menos importante. Nada de esto está hecho todavía.

## 1. Control de versiones ✅ (hecho el 2026-11-26: commit inicial y etiqueta v1.0.0)
- **El repo git no tiene ningún commit** (`master` vacío, todo sin seguimiento). No hay historial ni forma de volver atrás salvo las copias de la base de datos.
- Propuesta: primer commit con el estado actual (sin `.env`, `data/`), luego ramas por cambio y despliegue desde un commit conocido.

## 2. Módulos demasiado grandes
| Archivo | Líneas | Mezcla |
|---|---|---|
| `bot/cogs/events.py` | ~1330 | vistas/botones, render del embed, ciclo de vida, #content, canales de voz, apuntar a mano, comandos |
| `bot/web.py` | ~1290 | sesiones, API de todas las pestañas **y** lógica de negocio (cálculo del split, tablón, `money_kind`, validación de builds) |
| `bot/web_static/app.js` | ~1600 | todas las pestañas en un archivo |
| `bot/cogs/split.py` | ~690 | |

Propuesta: paquetes por dominio, p. ej.
```
bot/
  core/        config, db (conexión + migraciones), net, albion (cliente API único), discord_utils (fmt, permisos)
  events/      models, render (embed/vista), lifecycle (tick, tidy), voice, signups, cog (comandos)
  economy/     ledger (add, tipos de movimiento), cog
  split/       cálculo puro, pagos, cog
  regear/  links/  tickets/  killfeed/  guildwatch/  activity/  backup/
  web/         app (sesión, middleware), routes/<pestaña>.py
  web_static/  js/<pestaña>.js
```
La web solo debería llamar a servicios, sin lógica propia.

## 3. Base de datos
- Esquema repartido entre `db.py` y 7 cogs; migraciones a mano con `ALTER TABLE` sin número de versión.
- Columnas muertas o de otra época: `event_templates.channel_id`, `mention`, `extras`; `events.extras`; `event_payouts.ok/error` y estados `partial/failed` (de cuando se pagaba con UnbelievaBoat).
- Propuesta: carpeta `migrations/` numerada + tabla `schema_version`; limpiar columnas muertas.

## 4. Tipos de movimiento por texto
`money_log` no guarda el tipo: la web lo adivina por el **texto del motivo** (`WebServer.money_kind`). Cambiar un texto rompe la clasificación. Propuesta: columna `kind` (y `ref` al reparto/reequip) rellenada al escribir; migrar lo viejo con la función actual.

## 5. Código repetido
- **5 clientes de la API de Albion** (killfeed, guildwatch, links, regear y buildimg/weaponemoji), cada uno con su sesión, reintentos y `t=`. → un `AlbionClient` común.
- **5 `fmt()`** iguales (economy, split, regear, links, killfeed).
- Comprobaciones de permisos repartidas (`owner()`, `organizer()`, `can_manage_event`, `can_manage_any`, `_staff_check`, `is_staff` ×2).

## 6. Estado en memoria que se pierde al reiniciar
`_cancel_keep` (canceladas 60 s) y `_voice_grace` en events.py. Al reiniciar, una cancelada puede durar menos o un canal borrarse antes. Persistirlos o derivarlos de la base de datos.

## 7. Documentación y textos desfasados
- `README.md`: con voseo y solo habla de tickets y de la primera versión de eventos.
- `.env.example`: le faltan muchas variables.
- Docstrings viejos: economy («staff (Gestionar servidor o Organizador)» → ahora solo el dueño), db.py («configuración de tickets»), comentarios de UnbelievaBoat, split («% del neto»).
- `config.py`: comentario huérfano «Canal de voz privado por actividad» y listas de IDs parseadas de formas distintas.
- `/ayuda` y la chuleta de 📋・comandos-staff.

## 8. Herramientas fuera del repo
`hdr.py` (llamar a la API de la web como el dueño) vive en `/tmp` del portátil y se pierde. → `tools/webcall.py` en el repo, o comandos de administración propios.

## 9. Sin tests
Ninguno. Lo más valioso de probar: el cálculo del split, `missing_slots`, `money_kind`, `apply_slots` / `_edit_roles` y el orden de `tidy`. El cálculo del split debería ser una función pura para poder probarlo.

## 10. Configuración con IDs reales por defecto
`config.py` lleva los IDs del servidor como valores por defecto. Es cómodo, pero mezcla código y datos. Alternativa: dejarlos solo en `.env` (con `.env.example` completo) o en un `servidor.toml` versionado.

## Orden propuesto
1. ~~Commit inicial~~ ✅ (v1.0.0).
2. Tests del cálculo del split y de las funciones puras.
3. `core/albion.py` + `core/fmt` + permisos comunes.
4. Partir events.py y web.py por dominio (sin cambiar comportamiento).
5. Migraciones numeradas + columna `kind` en money_log.
6. README, `.env.example`, `/ayuda`, chuleta.

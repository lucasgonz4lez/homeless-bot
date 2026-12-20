# Actividades (cogs/events.py)

El módulo más grande (~1300 líneas). Actividades estilo Raid-Helper con contenidos, plantillas, builds, canal de voz propio y la web.

## Conceptos
- **Contenido** (`event_contents`): tipo de actividad fija (Grupales, Estática, Rastreos, AVA…) con sus roles y las **builds** de cada rol. Lo crean dueño y Organizadores; borrarlo, solo el dueño.
- **Plantilla** (`event_templates`): título, descripción, imagen y el contenido del que salen los roles. Solo Organizadores.
- **Evento / actividad** (`events`): una publicación concreta. Copia roles y builds del contenido al publicarse; `sync_content()` la actualiza mientras esté abierta si cambian las builds.

## Ciclo de vida
```
publicar (web) ─► open ──(15 min antes: remind)──► hora de inicio ─► closed (save_roster) ─► voz 10 min ─► hilo en #splits
                    └─ cancelar (web/Discord) ─► cancelled
cancelled/closed ─ «Sí se hizo» ─► closed   ·   cancelled ─ «Reactivar» o cambiar hora futura ─► open
```
- **Publicar**: mensaje en #content mencionando Ganker y contenido (`EVENT_MENTION_ROLE_IDS`).
- **Recordatorio** (`REMIND_MINUTES`=15): MD a cada apuntado (si los tiene cerrados, se le menciona en una respuesta) y se crea el canal de voz.
- **Inicio** (`tick`, cada 30 s): siempre `closed` + `save_roster`, aunque falten plazas (desde v1.5.0 ya no se autocancela). Si se hizo o no lo decide la voz → [[03_MODULES/splitthreads]].
- **Cambiar hora**: botón 🕒 (siempre activo, también en cerradas y canceladas) o la web. Una hora futura **reabre** la actividad y la republica sin avisar. No se puede si ya tiene un reparto no deshecho.
- **Recuperar** (Splits → Cancelados): «✅ Sí se hizo» (`restore_event(done=True)`) o «↩️ Reactivar» (si aún no ha empezado).

## Mensaje del evento
- Embed (`build_embed`) estilo Raid-Helper: columnas de roles equilibradas (máx. 3), cada jugador con el emoji de su arma (`weaponemoji`) o del rol, contador «👥 N (+tentativos)».
- Botones (`build_view`): uno por rol (máx. 20) + Tentativo, Ausente, Desapuntarme, 🕒 Cambiar hora. `custom_id` = `ev:<id>:<idx|t|a|x|h>`. Cerrada: todo desactivado salvo la hora. Cancelada: solo la hora.
- Rol con builds: el botón abre un menú privado con imagen de todas las builds numeradas (`buildimg.render_many`); al elegir, se apunta y se enseña la imagen de esa build.

## #content limpio (`tidy`)
Cada 5 min y tras cada cambio: en #content solo quedan las **abiertas** (la más próxima abajo, republicando en silencio para ordenar), las **cerradas durante 2 h** (`CLOSED_GRACE`) o hasta `keep_msg_until`, y las **canceladas 60 s** (`CANCELLED_GRACE`, en memoria `_cancel_keep`). Las respuestas a un anuncio se van con él. Los fijados no se tocan. Si se borra a mano el mensaje de una **abierta**, el bot la da por cancelada.

## Canal de voz por actividad (`sync_voice`, `cleanup_voice`)
- Se crea al avisar: «🎯 <título>» en 🔊 VOZ. Lo **ven** Ganker/contenido/cooldown (`EVENT_VOICE_VIEW_ROLE_IDS`); **entran** solo los apuntados con rol, el creador y Jockie. Límite = esas personas.
- Se borra cuando, pasados 20 min del inicio (`VOICE_EMPTY_AFTER`), está vacío, o a las 12 h (`VOICE_MAX_AGE`). Cancelar **no** lo borra. `keep_voice=1` → nunca se borra solo.

## Apuntar a otros
`/apuntar evento jugador rol [build]`, `/desapuntar evento jugador` y la sección Apuntados de la web (`manual_signup`, `manual_remove`). Creador, Organizador o dueño. Puede pasarse del límite (avisa). En una cerrada actualiza también `event_roster`.

## Permisos
`can_templates` = rol Organizador. `can_manage_event` = creador u Organizador. `can_manage_any` = eso o el dueño.

## Constantes
`MAX_ROLES=20`, `VOICE_EMPTY_AFTER=20 min`, `VOICE_MAX_AGE=12 h`, `CLOSED_GRACE=2 h`, `CANCELLED_GRACE=60 s`.

> **v1.7.1 (2026-12-20)**: la limpieza de #content (`tidy`) está desactivada (`CONTENT_CHANNEL_ID = 0`). #content es un canal normal donde los Ganker escriben y nada se borra.

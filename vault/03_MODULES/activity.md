# Panel de actividad (cogs/activity.py)

> **Desactivado desde v1.6.0 (2026-12-20)**: el servidor pasa a comunidad de gankeo. El cog no se carga (ver `EXTENSIONS` en `bot/main.py`) y su canal se borró; los mensajes están en `data/snapshot-canales-borrados-2026-12-20.json`.

Canal 📊・actividad (solo lectura). Mide a los que tienen Ganker, contenido o cooldown (`ACTIVITY_ROLE_IDS`).

- **Registro**: sesiones de voz (`activity_voice`; cambiar de canal no cuenta como entrada), mensajes por día (`activity_msgs`), última vez visto (`activity_seen`). Los bots no cuentan.
- **Latido** cada minuto (`beat`): si el bot se apaga, las sesiones abiertas se cierran a la hora del último latido; al volver se abren las de quien siga en voz.
- **Historial**: la primera vez contó los mensajes de los 60 días anteriores (`ACTIVITY_BACKFILL_DAYS`). La voz cuenta desde el 20/11/2026.
- **Panel** cada 2 min, solo edita lo que cambia: resumen, top 10 semana, top 10 mes, 20 menos activos semana y mes. Línea: tiempo en voz, entradas, mensajes y un punto de última actividad (🟢 <1 d o en voz, 🟡 <2 d, 🟠 <7 d, 🔴 más, ⚫ sin registro). Si alguien borra un mensaje, se republica entero.

# Hilos de reparto automáticos (cogs/splitthreads.py)

> **Desactivado desde v1.6.0 (2026-12-20)**: el servidor pasa a comunidad de gankeo. El cog no se carga (ver `EXTENSIONS` en `bot/main.py`) y su canal se borró; los mensajes están en `data/snapshot-canales-borrados-2026-12-20.json`.

Desde v1.5.0 (2026-11-26). Sustituye a abrir a mano un mensaje + hilo en #splits y escribir «.» para hacer `/split`.

## Cuándo se abre el hilo
- Las actividades **ya no se cancelan solas** al empezar aunque falten plazas: se cierran siempre (`closed` + lista final).
- Cada minuto, para las cerradas de las últimas 6 h sin hilo ni marca: ¿hay en un mismo canal de voz al menos la **mitad** de sus apuntados con rol (mínimo 2; 1 si solo había 1)? Si sí, suma 1 minuto (`events.voice_minutes`). Los minutos se **acumulan**: una salida puntual no reinicia.
- Con **10 min** juntos: mensaje en #splits «**Título · dd/mm/aaaa HH:MM**» con quién estuvo en voz y quién no, hilo con ese nombre, «.» y un mensaje con botones.
- Si no se juntan en voz, no se abre hilo: la actividad sigue en la web (Splits → pendientes).

## Botones del hilo (solo el dueño)
| Botón | Qué hace |
|---|---|
| 💰 Repartir | Enlace personal a la página del reparto; el anuncio sale en ese hilo (`split_thread`) |
| 🚫 Sin split | `no_split = 1`: se hizo (cuenta asistencia) pero no se reparte |
| ❌ No se hizo | `split_skip = 1`: fuera de repartos y asistencia |
| ↩️ Pendiente | Quita las dos marcas |

## Estado visible desde #splits
El embed del mensaje dice el estado y se repinta cada minuto si cambia: 💰 Pendiente de split · ⏳ Repartido (se abona en…) · ✅ Repartido · 🚫 Sin split · ❌ No se hizo. Reacciones: ✅ (la pone el reparto), 🚫 y ❌.

## Datos
Columnas en `events`: `voice_minutes`, `voice_users` (JSON), `voice_channel_seen`, `split_post_id` (= id del hilo), `split_ctrl_id`, `split_status_shown`. Simulacro: `tests/simulacro_hilos_split.py`.

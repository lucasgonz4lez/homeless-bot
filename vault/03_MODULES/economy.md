# Economía (cogs/economy.py)

Saldos propios (sustituye a UnbelievaBoat, expulsado el 2026-11-05). La plata es virtual: se paga en el juego y luego se quita del saldo.

## Cuentas especiales
- **Bote del gremio** = saldo del propio bot. Recibe descuentos de los splits (si compra el gremio), donaciones y saldos de quien se va. Paga los reequips.
- **El dueño** es una cuenta más («Tuyo» en `/dinero banco`).

## Panel de #balance (desde v1.3.0)
#balance es de **solo lectura**: un mensaje fijado del bot (tabla `balance_panel`) con el bote del gremio, el dinero en saldos, el top 5 y cómo funciona. Se actualiza **al momento** cuando cambia cualquier saldo (`Economy.add` → `panel_soon`, espera 2 s para juntar los cambios de un reparto), además de una revisión cada 3 min; se vuelve a publicar si lo borran. Botones persistentes (`bal:me`, `bal:top`, `bal:log`, `bal:web`) con respuesta **privada**: mi saldo, clasificación (top 25 + tu puesto), mis últimos 10 movimientos y la web en Movimientos (`go=money`).

El 2026-11-26 se borraron los mensajes antiguos de #balance (268, desde el 10/07); copia en `data/snapshot-balance-2026-11-26.json` del portátil.

## Comandos
| Comando | Quién | Dónde | Qué |
|---|---|---|---|
| `/bal [usuario]` | todos | cualquiera (privado) | Saldo y posición |
| `/top` | todos | cualquiera (privado) | Clasificación (sin el bot) |
| `!bal`, `!lb`… | — | — | Ya no funcionan: el bot indica el panel y borra el mensaje a los 10 s |
| `/dinero añadir usuario cantidad [motivo]` | dueño | | Crea dinero |
| `/dinero dar usuario cantidad [desde] [motivo]` | dueño | | Pasa dinero de su saldo o del bote a alguien (transferencia); **le llega un MD** con la cantidad, quién, motivo y saldo |
| `/dinero quitar usuario cantidad\|todo [motivo]` | dueño | | Resta (p. ej. al pagarle en el juego) |
| `/dinero reclamar usuario` | dueño | | Pone a 0 y dice cuánto era («Balance pagado») |
| `/dinero fijar usuario cantidad` | dueño | | Saldo exacto |
| `/dinero historial usuario` | dueño | | Últimos 15 movimientos |
| `/dinero banco` | dueño | | Total: tuyo, comunidad (bote) y lo que se debe a la gente |

Todas las respuestas de `/bal`, `/top` y `/dinero` son **privadas** (solo las ve quien usa el comando). `/dinero` está oculto al resto (`default_permissions(administrator)`) y además comprueba `owner_id`. Cantidades: `1500000`, `1.5m`, `300k` (`split.parse_amount`).

## API para otros cogs
`Economy.add(guild_id, user_id, delta, reason, by_id, commit=True)` → saldo nuevo. Siempre escribe en `money_log`. `balance()`, `top()`, `rank()`.

## Salidas del servidor
`on_member_remove` + `sweep_left` (cada hora, confirma con `fetch_member`): el saldo de quien se va pasa al bote («Salió del servidor»).

## Tipos de movimiento (web Movimientos)
Se deducen del **texto del motivo** en `WebServer.money_kind`: split, split_undo, bank (parte del bot en un reparto), donation, donation_undo, transfer («Dado a…/Recibido de…»), regear, regear_undo, claim («Reclamado»), left, add, remove. ⚠️ Cambiar un texto de motivo rompe la clasificación → ver [[07_RESTRUCTURE/observaciones]].

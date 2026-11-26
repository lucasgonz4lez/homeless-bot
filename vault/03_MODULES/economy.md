# Economía (cogs/economy.py)

Saldos propios (sustituye a UnbelievaBoat, expulsado el 2026-11-05). La plata es virtual: se paga en el juego y luego se quita del saldo.

## Cuentas especiales
- **Bote del gremio** = saldo del propio bot. Recibe descuentos de los splits (si compra el gremio), donaciones y saldos de quien se va. Paga los reequips.
- **El dueño** es una cuenta más («Tuyo» en `/dinero banco`).

## Comandos
| Comando | Quién | Dónde | Qué |
|---|---|---|---|
| `/bal [usuario]`, `!bal` | todos | solo #balance | Saldo y posición |
| `/top`, `!lb`, `!top`, `!leaderboard` | todos | solo #balance | Clasificación (sin el bot) |
| `/dinero añadir usuario cantidad [motivo]` | dueño | | Crea dinero |
| `/dinero dar usuario cantidad [desde] [motivo]` | dueño | | Pasa dinero de su saldo o del bote a alguien (transferencia) |
| `/dinero quitar usuario cantidad\|todo [motivo]` | dueño | | Resta (p. ej. al pagarle en el juego) |
| `/dinero reclamar usuario` | dueño | | Pone a 0 y dice cuánto era («Balance pagado») |
| `/dinero fijar usuario cantidad` | dueño | | Saldo exacto |
| `/dinero historial usuario` | dueño | | Últimos 15 movimientos |
| `/dinero banco` | dueño | | Total: tuyo, comunidad (bote) y lo que se debe a la gente |

`/dinero` está oculto al resto (`default_permissions(administrator)`) y además comprueba `owner_id`. Cantidades: `1500000`, `1.5m`, `300k` (`split.parse_amount`).

## API para otros cogs
`Economy.add(guild_id, user_id, delta, reason, by_id, commit=True)` → saldo nuevo. Siempre escribe en `money_log`. `balance()`, `top()`, `rank()`.

## Salidas del servidor
`on_member_remove` + `sweep_left` (cada hora, confirma con `fetch_member`): el saldo de quien se va pasa al bote («Salió del servidor»).

## Tipos de movimiento (web Movimientos)
Se deducen del **texto del motivo** en `WebServer.money_kind`: split, split_undo, bank (parte del bot en un reparto), donation, donation_undo, transfer («Dado a…/Recibido de…»), regear, regear_undo, claim («Reclamado»), left, add, remove. ⚠️ Cambiar un texto de motivo rompe la clasificación → ver [[07_RESTRUCTURE/observaciones]].

# Repartos (cogs/split.py + web)

> **Reactivado en v1.8.0** (solo desde la web del dueño; los anuncios van al canal de la actividad porque `SPLITS_CHANNEL_ID = 0`). Antes: **desactivado en v1.6.0 (2026-12-20)**: el servidor pasa a comunidad de gankeo. El cog no se carga (ver `EXTENSIONS` en `bot/main.py`) y su canal se borró; los mensajes están en `data/snapshot-canales-borrados-2026-12-20.json`.

Solo el **dueño del servidor**. `/split` (oculto al resto) da un enlace a la página del reparto; también se llega desde la pestaña Splits.

## Página del reparto
1. **Bolsas** e **items** (valor del loot).
2. **¿Quién compra el loot?**: el gremio (por defecto; lo descontado va al bote) o una persona (lo descontado no va a nadie).
3. **Descuentos globales** (`split_settings`, sobre bolsas, items o total), marcables por reparto.
4. **Costes extra** del reparto: cantidad × veces (cobra el creador o un jugador) o «% extra» (un jugador cobra más partes, máx. 200 %).
5. **Jugadores**: la lista final (`event_roster`); se pueden quitar o añadir miembros del servidor.
6. Vista en directo y «Confirmar y pagar».

## Estados
`pay()` → **pending** 3 h (`CREDIT_DELAY`, no toca saldos) → `credit_due` (cada min) o «Abonar ya» → **paid** (suma a cada saldo en una transacción). Deshacer: si pending, cancela sin tocar saldos; si paid, resta lo cobrado. Un evento solo se reparte una vez (salvo que se deshaga). «✏️ Modificar y volver a repartir» abre la página ya rellenada (`request`).

## Hilo de la actividad
Desde v1.5.0 el hilo en #splits lo abre el bot cuando detecta la actividad en voz → [[03_MODULES/splitthreads]]. `/split` dentro de cualquier hilo sigue funcionando.

## Anuncio
En el hilo donde se hizo `/split` o en #splits: menciona a cada uno con su cantidad, embed del desglose, ✅ del bot y botón **🎁 Donar mi parte al gremio** (`split:donate:<sid>`).

## Donaciones
`donate()` pasa lo cobrado en ese reparto al bote (si aún lo tiene en saldo). En pending queda apuntada y se aplica al abonar. El dueño también puede marcar o anular donaciones en la web (`POST /api/split/{sid}/donate {user_id, undo}`).

## Pendientes y marcas
Pestaña Splits → pendientes. «No se hizo» (`split_skip`: fuera de repartos y asistencia) y «🚫 Sin split» (`no_split`: cuenta asistencia, no se reparte). Cancelados (30 días): «Sí se hizo», «Reactivar», «🕒 Cambiar hora».

## Añadir split (v1.9.0)
Desde la web: botón «➕ Añadir split» (título, por defecto «Gankeo», y fecha). Crea una actividad ya terminada sin apuntados en `NEW_SPLIT_CHANNEL_ID` y abre su página: los jugadores se añaden ahí. Pensado para gankeos; el botón de gankeo «de un par de números» que quiere el dueño puede salir de aquí.

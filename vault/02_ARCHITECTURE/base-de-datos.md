# Base de datos

SQLite en `data/bot.db` (en el portátil). Una sola conexión aiosqlite (`bot.db.conn`), compartida por todos los cogs. Copia diaria → [[03_MODULES/backup]].

## Dónde se define cada tabla
El esquema está **repartido**: `bot/db.py` tiene el base y cada cog añade el suyo en `cog_load`. Las columnas nuevas se añaden con una lista de migraciones (`ALTER TABLE … ADD COLUMN`) en `Database.connect`.

| Tablas | Dónde |
|---|---|
| ticket_config, ticket_types, tickets, autodelete, welcome_config | `db.py` |
| event_templates, event_contents, build_requests, events, event_signups, event_signup_log, event_roster, event_splits, event_payouts, vista event_attendance | `db.py` |
| split_donations, split_settings | `cogs/split.py` |
| balances, money_log, balance_panel | `cogs/economy.py` |
| albion_links | `cogs/links.py` |
| killfeed_seen, kill_events, item_names | `cogs/killfeed.py` |
| regears, regear_cache, market_prices | `cogs/regear.py` |
| albion_guild_members | `cogs/guildwatch.py` |
| activity_voice, activity_msgs, activity_seen, activity_state | `cogs/activity.py` |
| temp_voice | `cogs/tempvoice.py` |
| security_state | `cogs/security.py` |

## Tablas clave
### events
Una actividad publicada. `status`: `open` → `closed` (empezó) o `cancelled`. `roles` es una **copia** JSON de los roles al publicar (`[{emoji,name,max,builds[]}]`). Columnas añadidas: `extras`, `split_skip` (no se hizo), `no_split` (se hizo, sin reparto), `voice_channel_id`, `keep_voice` (su canal no se borra solo), `keep_msg_until` (cerrada que sigue en #content hasta esa hora). `message_id` queda NULL cuando el mensaje ya no está en #content.

### event_signups / event_signup_log / event_roster
- `event_signups`: estado actual. `role_idx` = índice en `events.roles`; **-1 tentativo, -2 ausente**. `build` = nombre de build.
- `event_signup_log`: historial (join / change / leave).
- `event_roster`: lista final guardada al empezar (`save_roster`); es lo que usa el split. Se vuelve a guardar si se apunta a alguien a mano en una cerrada.
- Vista `event_attendance`: quién fue a qué (cerradas, sin `split_skip`, solo roles reales).

### event_splits / event_payouts / split_donations / split_settings
- `event_splits.status`: `pending` (3 h de margen; 24 h hasta v1.5.0) → `paid`; `undone` si se deshace. Guarda bolsas, items, descuentos, comprador (`buyer_id`), `request` (lo rellenado, para modificar), `message_id/message_channel` del anuncio.
- `event_payouts`: cada pago (concepto «Parte», coste extra o «Descuentos» al bot).
- `split_donations`: quién donó su parte al bote (una por reparto y persona).
- `split_settings.discounts`: descuentos globales (p. ej. «Descuento» 15 % al total).

### balances / money_log
Saldo por persona (`balances`) y cada movimiento con motivo, quién lo hizo y saldo resultante (`money_log`). **El bote del gremio es el saldo del propio bot** (`user_id` = id del bot). El tipo de movimiento en la web se deduce del **texto** del motivo (`WebServer.money_kind`) → [[03_MODULES/economy]].

### Otras
- `albion_links`: Discord ↔ personaje de Albion (un personaje por cuenta), con `albion_guild`.
- `kill_events`: cada kill/muerte del gremio (no se borra), con `battle_id`.
- `regears`: muertes candidatas a reequip y su estado.
- `albion_guild_members`: última lista del gremio (`joined_at` NULL = ya estaba al empezar; `left_at` = ya avisado).
- `activity_*`: sesiones de voz, mensajes por día, última vez visto y estado del panel.

## Consultas útiles (en el portátil)
```bash
sqlite3 ~/discord-bot/data/bot.db "SELECT id, title, status, datetime(start_ts,'unixepoch') FROM events ORDER BY id DESC LIMIT 10"
```
Ojo con las comillas: dentro de `ssh "…"` usar comillas simples en el SQL (ver [[04_OPERATIONS/recetas]]).

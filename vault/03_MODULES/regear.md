# Reequips (cogs/regear.py)

El dueño repone el equipo de quien muere en una actividad, pagando del **bote del gremio**. Pestaña Reequips de la web (solo dueño).

## Qué muertes salen
- Muertes de `kill_events` de alguien **apuntado con rol** en una actividad cerrada (y no «no se hizo»), desde 10 min antes del inicio hasta 4 h después (`WINDOW`). Se le reconoce por `albion_links` o por el nombre con el que se apuntó.
- También muertes de vinculados **no apuntados** en la **misma pelea** (`battle_id`) que alguien apuntado («⚔️ misma pelea»). `fill_battles` rellena los battle_id viejos.
- Últimos 30 días (`LOOKBACK`).

## Valorar y pagar
«Valorar» pide el equipo exacto de la muerte (`/events/{id}`) y el precio de venta más barato en las ciudades (Albion Data Project, europe, sin Mercado negro; caché 1 h en `market_prices`). Por defecto cuenta arma, secundaria, casco, pecho, botas y capa. **Pagar**: resta del bote, suma a la persona y le manda MD con embed (la web avisa si no llegó). **Descartar** y **Deshacer** (también con MD).

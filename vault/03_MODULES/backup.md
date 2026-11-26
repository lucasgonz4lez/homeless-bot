# Copia diaria (cogs/backup.py)

- A las 04:00 (Madrid) y al arrancar si falta la del día: copia consistente de `bot.db` con una conexión aparte, la **verifica** (integridad), la comprime y la guarda en `data/backups` (14 días) y la sube a 🗄️・copias.
- Si falla, avisa en el canal.
- **No incluye** `data/images` ni `data/icons`.
- Restaurar: bajar el `.db.gz`, `gunzip`, parar el bot, sustituir `data/bot.db`, arrancar.
- Además, antes de cada cambio manual de datos se hace una copia `data/bot.db.antes-<motivo>` (ver [[04_OPERATIONS/recetas]]).

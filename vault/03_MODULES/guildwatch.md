# Salidas del gremio (cogs/guildwatch.py)

- Cada 15 min compara `/guilds/<id>/members` (con `t=`) con `albion_guild_members`. La primera vez solo guarda.
- Si la API da menos de la mitad de los conocidos, no se fía. Si falta alguien, lo confirma con `/players/<id>` antes de avisar; si ha vuelto de verdad, se limpia `left_at`.
- Al confirmar una salida: marca `left_at`, actualiza `albion_links.albion_guild`, **quita los roles del gremio** a su cuenta vinculada (`GUILD_ROLE_IDS`, por defecto solo MIEMBRO; contenido no, porque lo tienen aliados) y manda un embed «🚪 X se ha ido del gremio en Albion» a #ticket-logs (gremio nuevo, desde cuándo, Discord, roles quitados y los que quedan).
- No avisa de entradas.
- Limitación: quien no está vinculado no se detecta en Discord.

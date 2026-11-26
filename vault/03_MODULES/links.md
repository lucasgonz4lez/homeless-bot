# Vínculos Discord ↔ Albion (cogs/links.py)

- Botón persistente `link:open` (en cada ticket y en 🔗・vincular): modal con el nick → búsqueda exacta en la API → confirmar → guarda en `albion_links`, pone el nick como apodo y lo apunta en el ticket y en #ticket-logs.
- Un personaje solo puede estar vinculado a una cuenta.
- Rol **🔗 Vinculado** (`LINKED_ROLE_ID`): se pone al vincular, se quita al desvincular, se repone al volver a entrar y `sync_roles()` lo cuadra al arrancar.
- Staff: `/vinculo ver|poner|quitar|faltan` (`faltan`: quién de MIEMBRO, contenido o cooldown no se ha vinculado).
- Lo usan: tickets (no aceptar sin vínculo), regear (reconocer muertes), guildwatch (quitar roles), killfeed/killstats.

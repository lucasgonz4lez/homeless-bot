# Decisiones de diseño

| Decisión | Por qué |
|---|---|
| Bot propio en vez de Ticket King/Raid-Helper/UnbelievaBoat | Control total y adaptarlo al gremio |
| SQLite + una conexión aiosqlite | Un solo proceso, pocos datos, copia fácil |
| Web dentro del bot (aiohttp) sin OAuth | La identidad la da el bot con un enlace firmado de 15 min |
| Túnel rápido de cloudflared | Sin abrir puertos; a cambio la URL cambia al reiniciar |
| Bote del gremio = saldo del bot | Reutiliza la economía sin tablas nuevas |
| Split con 24 h de margen | Poder revisar antes de tocar saldos |
| Tipo de movimiento deducido del motivo | Rápido de hacer; frágil (ver reestructuración) |
| ~~Actividades que no se llenan se cancelan~~ (hasta v1.5.0) | Sustituido: si se hizo lo decide la voz (10 min juntos) y el dueño en el hilo |
| Cancelar no borra el canal de voz (2026-11-20) | La gente seguía ahí |
| Cambiar hora reabre (2026-11-20) | Mover actividades ya cerradas o canceladas |
| `t=` en todas las peticiones a gameinfo | Un nodo devolvía datos de días atrás |
| guildwatch solo quita MIEMBRO | contenido lo tienen aliados de otros gremios |
| Emojis de arma como emojis de aplicación | No gastan huecos del servidor |

# Tickets (cogs/tickets.py)

Reclutamiento al estilo Ticket King.

- Panel en #postulación con botón `ticket:open:<tipo>` (sin formulario: se abre el canal y la persona escribe sus datos, ver `REQUIRED_INFO`). Un ticket abierto por persona.
- Canal privado en 🎫 TICKETS: usuario, staff (cazapanchos) y bot.
- Botones del ticket: **Aceptar como ganker** (da Ganker; hasta v1.6.1 se llamaba «Aceptar como miembro»), **Aceptar como contenido** (da contenido), **Cerrar** (con confirmación). Solo staff. **No se puede aceptar sin vincular** la cuenta de Albion (botón `link:open` dentro del ticket).
- Al cerrar: transcripción `.txt` a #ticket-logs y por MD; el canal se borra a los 5 s.
- `Tickets.log_event(guild, embed)` es el canal de logs del staff que usan otros cogs (vínculos, guildwatch).

## Comandos
- Admin (`/tickets`): `config`, `roles`, `tipo-agregar`, `tipo-quitar`, `tipos`, `panel`.
- Staff dentro del ticket (`/ticket`): `cerrar`, `agregar`, `quitar`, `renombrar` (2 veces cada 10 min, límite de Discord).

Regla del dueño: **no abrir las transcripciones de tickets de Perchas**.

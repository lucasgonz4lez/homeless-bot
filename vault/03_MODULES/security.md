# Seguridad (cogs/security.py + límite de la web)

Desde v1.2.0 (2026-11-26). Avisos en **🛡️・seguridad** (1575600258409300029, STAFF, solo admins; `SECURITY_CHANNEL_ID`). Lo grave menciona al dueño.

## Anti-raid
- 8 entradas en 60 s → **modo raid**: verificación del servidor a **Alta**, se expulsa (con MD) a las cuentas de menos de 7 días que entren. Se quita solo a los 15 min sin avalancha y devuelve la verificación anterior (guardada en `security_state`, sobrevive a reinicios).
- Fuera del modo raid, cada cuenta de menos de 7 días que entra se avisa (sin hacer nada).
- `/seguridad raid activar|desactivar` a mano.

## Anti-spam
No aplica a bots, dueño ni quien pueda gestionar mensajes.
- 6 mensajes en 5 s, el mismo texto 4 veces en 30 s (también entre canales) o 6+ menciones en un mensaje → se borran, **aislamiento** 10 min (1 h si repite en la hora) y aviso.
- Invitaciones de Discord de gente **sin** MIEMBRO, contenido ni cooldown → se borran y avisa.

## Anti-nuke y auditoría
Escucha el registro de auditoría (`on_audit_log_entry_create`). Ignora al dueño y a este bot (que borra tickets y canales temporales).
- 3 canales borrados, 3 roles borrados, 4 baneos o 5 expulsiones de una misma persona en 60 s → se le **quitan todos los roles** que el bot pueda y se avisa al dueño. Los roles por encima del bot o de integración (bots) hay que quitarlos a mano.
- Avisa de cada canal o rol borrado, bot añadido, rol al que se da Administrador y rol de administrador dado a alguien.

## Web
Middleware `ratelimit` en `web.py`, por IP real (`CF-Connecting-IP`): `/login` 20/min, `/api/` 240/min, resto 400/min, y escrituras (POST/PUT/DELETE) 60/min. Responde 429. Delante, el túnel de Cloudflare ya absorbe ataques grandes.

## Comandos
`/seguridad estado` (configuración, modo raid, ajustes del servidor) · `/seguridad raid activar|desactivar`. Oculto salvo administradores; solo dueño o administradores.

## Límites
Un bot no puede parar un DDoS contra Discord (eso lo hace Discord). Verificación del servidor en **Media** desde el 2026-11-26 (antes Baja; el modo raid la sube a Alta y vuelve a Media). Recomendados sin aplicar: **2FA obligatorio para moderar** (solo lo puede activar el dueño) y reglas de **AutoMod** de Discord.

## Simulacro
`tests/simulacro_seguridad.py` prueba el módulo sin Discord (raid de 12 cuentas, fin del raid, flood, mensaje repetido y reincidencia, menciones, invitación, admin que escribe rápido, GM que borra canales, dueño que borra canales). Uso en la cabecera del archivo. Pasado el 2026-11-26 (v1.2.1).

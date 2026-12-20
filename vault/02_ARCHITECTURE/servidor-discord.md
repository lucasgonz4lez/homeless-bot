# Servidor de Discord (Los Vagabundos)

Foto del 2026-11-26. Los IDs no cambian al renombrar. Para leer el estado actual: `python3 tools/dc.py info`.

## Roles (de arriba abajo)
| Rol | ID | Notas |
|---|---|---|
| BOTS | 1236701405272866909 | Administrador; lo tiene Homeless |
| GM | 1404535250503204915 | Jefes; únicos que escriben en #anuncios |
| Homeless (rol del bot) | 1567131545481777185 | |
| cazapanchos | 1531382374087135415 | Staff de tickets/reclutamiento; puede mover miembros |
| Ganker | 1404542735284965437 | Miembro del gremio; da acceso al servidor. Se quita solo al irse del gremio en Albion |
| Server Booster | 1534289406263820388 | |
| cooldown | 1567563974147313805 | **Debe ver exactamente lo mismo que contenido** |
| contenido | 1567193498208174110 | Gente de fuera del gremio que viene a actividades |
| Jockie Music | 1567195650922250366 | Bot de música (usuario 412347257233604609) |
| Organizador | 1567955297547321498 | Plantillas, contenidos, gestionar actividades |
| 🔗 Vinculado | 1569468978571776012 | Sin permisos; marca a quien vinculó su cuenta |

## Canales
**📢 INFORMACIÓN**: 📢・anuncios (1584292752173310093, solo GM escribe) · 📜・normas (1524473516697849866, mensaje fijado del bot 1567865581242163320) · 👋・bienvenidas (1584292761442721973, solo escribe el bot)

**📝 POSTULACIÓN**: 📝・postulación (1404539789591707749, panel de tickets; lo ve la gente sin rol) · 💬・chat-público (1584292738105479432)

**⚔️ GREMIO** (Ganker, contenido y cooldown):
| Canal | ID | Uso |
|---|---|---|
| ⚖️・balance | 1524716891371995187 | Panel fijo de saldos con botones (solo lectura) |
| 🎥・content | 1526217691147538433 | Anuncios de actividades (el bot lo mantiene limpio) |
| 🌐・web | 1568646362260840488 | Botón de entrar a la web (mensaje 1568646365570015283) |
| 🔗・vincular | 1568807074387857428 | Panel de vincular (mensaje 1568807076753313794) |
| 🎵・música | 1584292697999413429 | Jockie (`m!`), se borran los comandos a los 3 s |

**🎲 COSAS RANDOM** (solo Ganker, salvo excepciones): 💬・chat-general (1584292713455427768, también contenido/cooldown) · 🤡・racistadas · 💭・frases-célebres (solo GM y cazapanchos)

**🔊 VOZ** (1234953138583244812, aquí se crean los 🎯 de actividades y los canales temporales):
| Canal | ID | Quién |
|---|---|---|
| ➕ Crear canal | 1575598271630544926 | Ganker, contenido, cooldown; al entrar crea un canal temporal → [[03_MODULES/tempvoice]] |
| 🔊 General | 1234953138583244814 | Ganker, contenido, cooldown, Jockie |
| 🔊 General 2 | 1533150467893235792 | ídem |
| 🔊 General 3 | 1404546456882516139 | ídem |
| 🤫 No chapas | 1234953587671433397 | ídem, límite pequeño (Jockie ocupa plaza) |
| 🌍 Público | 1575474276021051534 | **Todos, también sin rol** (creado 2026-11-26) |
| 🎙️ Reclutamiento | 1361348193027100742 | Sin rol y cazapanchos entran; los roles lo ven pero no entran |

**🛠️ STAFF**: 🔒 Staff (voz) · 📋・comandos-staff (1568807998233641010, chuleta fijada 1568808000863473730: **actualizarla si cambian los comandos**) · 🔒・staff · 🗄️・copias (1584292779033624666, copias diarias) · 🛡️・seguridad (1575600258409300029, avisos de seguridad, solo admins)

**🎫 TICKETS** (1567135875022717024): 📋・ticket-logs (1584292704979001498, logs de tickets y avisos de guildwatch) + un canal por ticket abierto.

## Ajustes del servidor
Verificación **Media** (desde 2026-11-26) · 2FA para moderar: no · filtro de contenido explícito: todos.

## Reglas de visibilidad
- Sin rol: solo #postulación, #bienvenidas, 🎙️ Reclutamiento y 🌍 Público.
- contenido y cooldown: lo mismo entre ellos; menos que Ganker (no ven 🎲 salvo chat-general).
- Snapshots para deshacer cambios grandes en `data/snapshot-*.json` del portátil.

## 2026-12-20 · Comunidad de gankeo
- Se borraron 📢・cta, 💰・splits, ☠️・kills y 📊・actividad (mensajes en `data/snapshot-canales-borrados-2026-12-20.json`).
- El rol **Ganker** (`1404542735284965437`) se llama ahora **Ganker**; mismo ID, así que la configuración no cambia.
- Se expulsó a todos salvo el dueño, Tures, Fenix286, Metroid y Gerarkia25 (lista previa con roles en `data/snapshot-miembros-antes-expulsion-2026-12-20.json`). Saldos e historial de dinero a cero.
- Se recrearon vacíos música, ticket-logs, chat-general, racistadas, frases-célebres, chat-público, anuncios, bienvenidas, staff y copias (IDs nuevos; viejo→nuevo en `data/canales-recreados-2026-12-20.json`, mensajes en `data/snapshot-canales-limpiados-2026-12-20.json`). Se borró el ticket 71 (boyborox, expulsado).
- Roles borrados: GM, cazapanchos, cooldown, contenido, Organizador (copia en `data/snapshot-roles-2026-12-20.json`). Quedan Ganker, BOTS, 🔗 Vinculado y los de integración.
- Canal 🌐・web borrado con la web (v1.7.0).
- 🌐・web vuelto a crear vacío (`1584325927905529947`) en ⚔️ GREMIO, debajo de #content; de momento solo lo ve el dueño (@everyone sin «Ver canal»).
- Rol **Ganker abusador** (`1584329238973251815`, Administrador, se muestra aparte) justo debajo de BOTS. Lo tienen el dueño y dolaine2 (`695260579505373285`), que además tienen Ganker.

# Web (bot/web.py + bot/web_static)

Servidor aiohttp dentro del propio bot, puerto 8080. Sale a internet por **cloudflared** (túnel rápido, URL `https://…trycloudflare.com` que **cambia en cada reinicio**; el bot la lee de `http://cloudflared:2000/quicktunnel`). Si hay `WEB_PUBLIC_URL` fija, se usa esa.

## Acceso (sin OAuth)
1. `/eventos` en Discord o el botón «🌐 Entrar a la web» (`web:open`, en 🌐・web) dan un **enlace personal firmado** (15 min).
2. `/login?t=…` pone la cookie `ev_session` (7 días). `go=` lleva a una pestaña (`split-<id>`, `kills`…).
3. Cada petición: `auth()` (cualquiera con sesión), `organizer()` (rol Organizador), `owner()` (dueño del servidor).
4. Middleware `ratelimit`: límite de peticiones por IP (ver [[03_MODULES/security]]).
5. Middleware `errors`: las peticiones que no son GET deben ser `application/json` (bloquea formularios de otras webs); `EventError` → 400 con el texto.

## Pestañas
| Pestaña | Quién | Qué |
|---|---|---|
| Crear evento | todos | Elegir plantilla, día, hora, plazas por rol |
| Próximos | todos | Actividades abiertas; «Editar» (creador/Organizador/dueño): fecha, texto, plazas y **Apuntados** (apuntar/quitar a cualquiera) |
| Tablón | todos | Dinero conseguido, repartido, bote, asistencias, gráfico |
| Plantillas | Organizador | Plantillas y Contenidos (borrar contenidos: solo dueño) |
| Builds | todos ven; editan dueño/Organizador | Editor estilo Albion, propuestas de builds |
| Splits | dueño | Pendientes, cancelados (recuperar/cambiar hora), descuentos, registro y donaciones |
| Reequips | dueño | Muertes valorables, pagar/descartar/deshacer |
| Movimientos | todos | Todo `money_log` con filtros por tipo y persona |
| Kills | todos | Estadísticas 7/30/todo |

## API (resumen)
- Sesión: `/`, `/login`, `/logout`, `/api/me`
- Plantillas/contenidos/imágenes: `/api/templates`, `/api/contents[/id][/builds]`, `/api/images`, `/images/{name}`
- Builds propuestas: `/api/build-requests[/id/accept|reject|cancel]`
- Eventos: `GET/POST /api/events`, `PUT /api/events/{id}` (editar, también reabrir si la hora es futura), `POST …/cancel`, `GET/POST /api/events/{id}/signups`, `DELETE /api/events/{id}/signups/{uid}`
- Splits: `/api/split`, `/api/split/discounts`, `/api/split/event/{id}[/preview|/pay|/skip|/nosplit|/restore]`, `/api/split/{sid}/undo|credit|donate`
- Otros: `/api/kills`, `/api/board`, `/api/money`, `/api/regear[/id][/pay|reject|undo]`

## Frontend
`index.html` + `app.js` (~1600 líneas, sin framework, helper `el()` para crear nodos y `api()` para fetch) + `style.css` (tema oscuro tipo Discord). `albion.json` con objetos y habilidades (lo genera `tools/albion_data.py`). Los archivos llevan `?v=` y `no-cache` para no servir versiones viejas.

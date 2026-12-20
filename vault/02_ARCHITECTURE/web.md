# Web (bot/web.py + bot/web_static)

> **Retirada en v1.7.0 (2026-12-20)**: se borraron `bot/web.py`, `bot/web_static/` (salvo `albion.json`, que pasó a `bot/albion.json`), el túnel cloudflared, el canal 🌐・web, `/eventos` y los botones «Entrar a la web» / «Ver en la web». Sin la web ya no se pueden crear eventos ni plantillas. El dueño quiere en su lugar un **botón de gankeo** (poner un par de números y repartir), solo visible para él; pendiente.
>
> **Recuperada y recortada en v1.8.0 (2026-12-20)**: vuelve la web de antes, pero **solo entra el dueño** (`/login` y `auth()` rechazan a cualquier otro; `/eventos` oculto salvo administradores y solo da enlace al dueño). Pestañas visibles: Crear evento, Próximos, Plantillas y Splits; Tablón, Builds, Reequips, Movimientos y Kills están ocultas. Vuelve el túnel cloudflared. Botón «Entrar a la web» en 🌐・web (`1584325927905529947`).
>
> **v1.8.1**: la web solo tiene la pestaña **Splits** (Crear evento, Próximos y Plantillas ocultas; la API sigue). Título «Los Vagabundos · Splits».
>
> **v1.9.0**: botón **➕ Añadir split** en Splits → `POST /api/split/new {title, start_ts}` (solo dueño, fecha no futura) crea un evento `closed` sin roster en `NEW_SPLIT_CHANNEL_ID` (#content) y abre su página de split; ahí se añaden jugadores («add») y cantidades. El anuncio del reparto sale en #content.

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

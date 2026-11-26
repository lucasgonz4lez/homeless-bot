# Bot de tickets para Discord

Sistema de tickets en Python (discord.py) que corre en Docker:

- Un panel con botones, uno por tipo de ticket. Al tocar uno se abre un formulario que pide el motivo.
- Un canal privado por ticket. Solo lo ven el usuario, el staff y el bot. Cada usuario puede tener 1 ticket abierto a la vez.
- Botón **Cerrar** (solo staff, con confirmación).
- Al cerrar un ticket se genera una transcripción `.txt`. Se manda al canal de logs y por DM al usuario, y después se borra el canal.

## 1. Crear el bot en Discord (una sola vez)

1. Entrá a https://discord.com/developers/applications → **New Application** y ponele un nombre.
2. En **Bot** → **Reset Token**, copiá el token. Va al `.env` y no se comparte con nadie.
3. En la misma pestaña, activá **Message Content Intent** (lo usan las transcripciones).
4. Copiá el **Application ID** desde *General Information*.
5. Invitá el bot abriendo esta URL. Reemplazá `APP_ID` por tu ID:
   ```
   https://discord.com/oauth2/authorize?client_id=APP_ID&permissions=268561424&scope=bot+applications.commands
   ```
   Elegí el servidor y autorizá. **Necesitás permiso de "Administrar servidor"** en ese servidor. Un link `discord.gg/...` no sirve para meter bots.
   La URL ya incluye estos permisos: Ver canales, Enviar mensajes, Gestionar canales, Gestionar roles, Gestionar mensajes, Insertar enlaces, Adjuntar archivos y Leer historial.
6. Para sacar el ID del servidor: Ajustes de usuario → Avanzado → **Modo desarrollador**. Después hacé clic derecho en el servidor → **Copiar ID**.

## 2. Configurar y levantar

```bash
cp .env.example .env      # completá DISCORD_TOKEN y GUILD_ID
mkdir -p data
docker compose up -d --build
docker compose logs -f    # debería decir "Conectado como ..."
```

El bot se reinicia solo (`restart: unless-stopped`). Los datos quedan en `./data/bot.db`.

## 3. Configurar los tickets en el servidor

1. Creá una categoría (ej. `TICKETS`), un rol de staff y, si querés, un canal de logs privado.
2. En **Ajustes del servidor → Roles**, poné el rol del bot **por encima** de los roles que tenga que manejar.
3. `/tickets config categoria:... rol_staff:... canal_logs:...`
4. Opcional: `/tickets tipo-agregar nombre:Soporte emoji:🛠️ descripcion:...`. Cada tipo agrega un botón al panel.
5. En el canal público de soporte: `/tickets panel`. Usá `\n` en la descripción para hacer saltos de línea.

## Comandos

| Comando | Quién | Qué hace |
|---|---|---|
| `/tickets config` | admins | categoría, rol de staff y logs |
| `/tickets tipo-agregar` / `tipo-quitar` / `tipos` | admins | gestionar tipos |
| `/tickets panel` | admins | publicar el panel |
| `/ticket agregar` / `quitar` | staff | sumar o sacar a alguien del ticket |
| `/ticket renombrar` | staff | renombrar el canal (máximo 2 veces cada 10 minutos) |
| `/ticket cerrar` | staff | cerrar con motivo opcional |
| `/ping`, `/ayuda` | todos | |

## Estructura

- `bot/main.py`: arranque, carga de módulos, sincronización de comandos y manejo de errores
- `bot/db.py`: SQLite
- `bot/cogs/tickets.py`: el sistema de tickets
- `bot/cogs/general.py`: `/ping` y `/ayuda`

Para sumar una función nueva, creás `bot/cogs/<nombre>.py` y lo agregás a `EXTENSIONS` en `main.py`.

## Eventos (estilo Raid-Helper)

- `/eventos` en Discord da un enlace personal (15 min) a la web de eventos; la sesión dura 7 días.
- **Plantillas**: solo el rol `EVENTS_ROLE_ID` (u organizadores con Gestionar servidor). Definen canal, menciones, roles con emoji y plazas, color, imagen y descripción.
- **Eventos**: cualquiera que vea el canal de una plantilla. Se publica con @everyone (o lo que diga la plantilla) y botones para apuntarse por rol, Tentativo, Ausente y Desapuntarme.
- `EVENT_REMIND_MINUTES` antes se avisa a los apuntados; al empezar se cierran las inscripciones.
- La web sale a internet por el contenedor `cloudflared` (túnel rápido, URL aleatoria que el bot lee solo).

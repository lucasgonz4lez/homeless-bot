# Despliegue

## Dónde corre
- **Producción**: portátil `omarchy-2` (MacBookPro12,1), `~/discord-bot`, IP dinámica (ahora `192.168.1.150`; `avahi-resolve -4 -n omarchy-2.local`). SSH con clave. Disco cifrado: al reiniciar pide la contraseña en pantalla. Carga limitada al 80 %.
- **Este PC**: `~/Work/discord-bot` es el **código fuente**; aquí el bot está parado.
- ⚠️ **Nunca** levantar el bot en dos sitios a la vez (mismo token).

## Contenedores (`docker-compose.yml`)
- `discord-bot`: imagen de `Dockerfile` (python:3.13-slim + fonts-dejavu-core), usuario 1000, `./data` → `/data`, `.env`.
- `discord-bot-tunnel`: `cloudflare/cloudflared:2025.1.0`, túnel rápido a `bot:8080`, métricas en `:2000`.

## Desplegar un cambio
```bash
# 1. copia de la base de datos
ssh 192.168.1.150 'cp ~/discord-bot/data/bot.db ~/discord-bot/data/bot.db.antes-<motivo>'
# 2. sincronizar código (sin datos, sin .env, sin vault)
rsync -a --delete --exclude __pycache__ --exclude .git --exclude data --exclude .env --exclude vault --exclude tests ./ 192.168.1.150:discord-bot/
# 3. reconstruir solo el bot y esperar a que conecte
ssh 192.168.1.150 'cd ~/discord-bot && docker compose up -d --build --no-deps bot; \
  until docker compose logs --since 1m bot 2>&1 | grep -q Conectado; do sleep 3; done'
```
- `--no-deps` para no reiniciar el túnel (cambiaría la URL de la web).
- Antes de desplegar: `python3 -m py_compile` de lo tocado y `node --check bot/web_static/app.js`.
- Al arrancar: se sincronizan los comandos, se repintan los eventos de las últimas 24 h y se limpia #content.

## Ver qué pasa
```bash
ssh 192.168.1.150 'cd ~/discord-bot && docker compose logs --since 10m bot'
ssh 192.168.1.150 'docker logs discord-bot-tunnel 2>&1 | grep trycloudflare | tail -1'   # URL de la web
```
Indicador en la barra de este PC: módulo `bot-homeless` del shell de Omarchy (`~/.config/omarchy/bar/scripts/bot-homeless`), marca ⚠ si el portátil no responde, el contenedor está parado o hay ERROR en los logs.

## Avisos normales en los logs
- `PyNaCl/davey is not installed`: el bot no usa voz, se ignora.
- `No pude poner el botón de donar al reparto 5: 404`: anuncio viejo borrado, inofensivo.
- 429 de la API de Albion o de Discord: se reintenta solo.

## Versiones (git)
Desde el 2026-11-26 el código está en git (`~/Work/discord-bot`) con copia en GitHub, repositorio **público** desde el 2026-12-04 `lucasgonz4lez/homeless-bot` (escaparate del CV del dueño) (remoto `origin`, rama `master`). Tras cada commit: `git push`; tras cada etiqueta: `git push --tags`. `.env` y `data/` no entran nunca.
- El 2026-12-04 se reescribió el historial para que los commits y etiquetas usen la dirección privada de GitHub (`206461809+lucasgonz4lez@users.noreply.github.com`): los hashes anteriores ya no existen. Copia del historial viejo en `~/Work/.archivo/discord-bot-antes-email-2026-12-04.bundle`. Al ser público, nunca subir datos personales, tokens ni `data/`.
- **Cada cambio = un commit** con mensaje en español que diga qué cambia para el servidor.
- **Cada despliegue = una etiqueta** `vX.Y.Z`: Y sube con funciones nuevas, Z con arreglos. `v1.0.0` = estado en producción al empezar.
- Se despliega **solo lo que está en un commit**: antes de `rsync`, `git status` limpio.
- Comprobar que producción coincide con el repo: `rsync -anc --delete --exclude __pycache__ --exclude .git --exclude data --exclude .env --exclude vault --exclude tests --itemize-changes ./ 192.168.1.150:discord-bot/` (sin salida, salvo `./`, = iguales).
- Volver a una versión: `git checkout vX.Y.Z` y desplegar (la base de datos no vuelve atrás: para eso están las copias).

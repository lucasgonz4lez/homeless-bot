#!/usr/bin/env bash
# Cambia el token del bot: lo pide sin mostrarlo, lo valida con Discord, lo guarda en .env y reinicia el bot.
set -euo pipefail
cd "$(dirname "$0")/.."

read -rsp "Pega el token nuevo y pulsa Enter (no se verá): " TOKEN
echo
TOKEN="$(printf '%s' "$TOKEN" | tr -d '[:space:]')"
[ -n "$TOKEN" ] || { echo "No has pegado nada."; exit 1; }

# Comprobar que el token funciona antes de tocar nada.
NAME="$(curl -s -H "Authorization: Bot $TOKEN" -H "User-Agent: DiscordBot (local-admin-tool, 1.0)" \
  https://discord.com/api/v10/users/@me | python3 -c 'import json,sys; print(json.load(sys.stdin).get("username",""))' 2>/dev/null || true)"
[ -n "$NAME" ] || { echo "❌ Discord no acepta ese token. Revisa que lo copiaste entero."; exit 1; }
echo "✅ Token válido para el bot: $NAME"

# Guardar en .env (con copia de seguridad, permisos solo para ti).
cp .env .env.bak
if grep -q '^DISCORD_TOKEN=' .env; then
  sed -i "s|^DISCORD_TOKEN=.*|DISCORD_TOKEN=$TOKEN|" .env
else
  echo "DISCORD_TOKEN=$TOKEN" >> .env
fi
chmod 600 .env .env.bak
echo "✅ Guardado en .env"

# Reiniciar el bot con el token nuevo y esperar a que conecte.
docker compose up -d --force-recreate >/dev/null 2>&1
echo -n "Reiniciando el bot"
for _ in $(seq 1 30); do
  if docker compose logs --since 1m 2>&1 | grep -q "Conectado como"; then
    echo; echo "✅ Bot conectado con el token nuevo."; rm -f .env.bak; exit 0
  fi
  echo -n "."; sleep 2
done
echo; echo "⚠️ El bot no ha confirmado la conexión. Mira los logs con: docker compose logs --tail 30"

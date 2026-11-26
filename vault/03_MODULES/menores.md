# Módulos menores

## general.py
`/ping` (latencia) y `/ayuda` (lista de comandos). ⚠️ Revisar que `/ayuda` esté al día.

## welcome.py
Bienvenida en 👋・bienvenidas y MD indicando #postulación. `/bienvenida config` y `/bienvenida probar`. Necesita `MEMBERS_INTENT=1` y el intent activado en el portal.

## autodelete.py
Borra mensajes que empiezan por un prefijo en un canal (los `m!` de Jockie en #música, a los 3 s). `/autoborrar activar|desactivar`.

## buildimg.py
Imagen de una build (rejilla 3×3 como el juego + montura + habilidades con icono y nombre + notas) y `render_many` (todas las builds de un rol numeradas). Pillow + `fonts-dejavu-core`. Iconos en `data/icons`.

## weaponemoji.py
Emojis de **aplicación** (no ocupan huecos del servidor) `w_<FAMILIA>` con el icono recortado del arma; se crean bajo demanda y al arrancar.

## net.py
`retry()` y `NET_ERRORS` para cortes de red.

## tools/
- `dc.py`: API REST de Discord con el token del bot → [[04_OPERATIONS/recetas]].
- `albion_data.py`: regenera `bot/web_static/albion.json` desde ao-bin-dumps (tras parches del juego).
- `cambiar-token.sh`: rota el token del bot.

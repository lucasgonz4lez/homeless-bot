# Canales de voz temporales (cogs/tempvoice.py)

«Entra para crear», como otros bots. Desde v1.1.0 (2026-11-26).

- Canal de entrada **➕ Crear canal** (1575598271630544926, primero de 🔊 VOZ; `TEMPVOICE_LOBBY_ID`). Lo ven y usan MIEMBRO, contenido y cooldown (como los General).
- Al entrar, el bot crea «🔊 <nombre>» justo debajo, con los **mismos permisos que la entrada** + Jockie, y mueve a la persona. Esa persona es el **dueño**: puede cambiar nombre y límite, mover y silenciar desde Discord.
- **Panel** en el chat del canal (botones persistentes `tv:*`): 🔒 Cerrar / 🔓 Abrir (conectar para los roles), 🙈 Ocultar / 👁️ Mostrar (ver), ✏️ Nombre, 👥 Límite, ✅ Dejar entrar, 🚫 Echar (desconecta y le deniega entrar), 👑 Pasar dueño. Solo el dueño o quien tenga Gestionar canales.
- Al cerrar u ocultar, los que están dentro reciben permiso propio para poder volver.
- Si el dueño se va y queda gente, pasa a quien lleve más tiempo dentro. **Vacío = se borra.**
- Una persona = un canal: si ya tiene uno, se la mueve a ese.
- Tabla `temp_voice` (channel_id, owner_id, created_at). Al arrancar se borran los vacíos y se atiende a quien esté esperando en la entrada.

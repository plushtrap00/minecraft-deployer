"""
config.py - Constantes globales y paths de la aplicación.
"""
import os
from pathlib import Path

# SERVERS_PATH permite sobreescribir la ruta via variable de entorno,
# útil en Docker (SERVERS_PATH=/servers) sin cambiar el comportamiento por defecto.
DEFAULT_SERVERS_PATH = Path(os.environ.get("SERVERS_PATH", str(Path.home() / "servers-minecraft")))
MC_DOMAIN = os.environ.get("MC_DOMAIN", "")
DEFAULT_SERVERS_PATH.mkdir(parents=True, exist_ok=True)

# Puerto de la interfaz web. install.sh/setup.py ya preguntan por este valor
# y lo guardan en .env; antes la app ignoraba la respuesta y siempre escuchaba
# en el 8000 fijo, así que elegir otro puerto en instalación nativa no hacía nada.
WEB_PORT = int(os.environ.get("WEB_PORT", "8000"))

# API key gratuita para buscar mods en CurseForge (console.curseforge.com/#/api-keys).
# Sin esta variable, la búsqueda en CurseForge queda deshabilitada pero Modrinth
# (que no requiere key) sigue funcionando normalmente.
CURSEFORGE_API_KEY = os.environ.get("CURSEFORGE_API_KEY", "")

TEMP_DIR = Path("uploads_temp")
TEMP_DIR.mkdir(exist_ok=True)

CONFIG_EXTENSIONS = {".toml", ".cfg", ".json", ".json5", ".jsonc", ".snbt", ".yaml", ".yml", ".properties", ".ini", ".txt"}

# MAX_LOG_LINES, LOG_CRASH_RETENTION_COUNT, GRACEFUL_STOP_TIMEOUT_SECONDS y el
# resto de números de ajuste (timeouts, tamaños de caché...) viven en
# app_constants.py / .APP_CONSTANTS, no aquí: a diferencia de este archivo (que
# lee .env, con secretos y config específica de esta instalación, en
# gitignore), esos son compartidos por todas las instalaciones y se pueden
# editar desde el panel de administración.

# Auto-actualización: si está habilitada, la app comprueba cada AUTO_UPDATE_
# INTERVAL_SECONDS si origin/main tiene commits nuevos y, si no hay ningún
# servidor de Minecraft corriendo ni ninguna subida/instalación en curso,
# hace git pull y se reinicia sola (ver services/app/auto_update.py). Apagado por
# defecto: actualizar y reiniciar la app sola es un cambio de comportamiento
# grande como para activarlo sin que el usuario lo pida explícitamente.
AUTO_UPDATE_ENABLED = os.environ.get("AUTO_UPDATE_ENABLED", "false").strip().lower() in ("1", "true", "yes", "si", "sí")
AUTO_UPDATE_INTERVAL_SECONDS = int(os.environ.get("AUTO_UPDATE_INTERVAL_SECONDS", "300"))

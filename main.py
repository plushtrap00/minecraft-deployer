"""
main.py - Punto de entrada de Server Deployer for Minecraft.

Crea la app FastAPI, registra todos los routers, y en __main__
ejecuta las tareas de limpieza antes de arrancar uvicorn.
"""
# Lo primero de todo, antes de cargar nada más de la app: si la última
# actualización no consigue arrancar, update_guard vuelve a la versión
# anterior (ver update_guard.py).
import update_guard

if __name__ == "__main__":
    update_guard.on_boot()

import mimetypes
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.gzip import GZipMiddleware

from services.app import i18n
from services.app.i18n_middleware import MessageTranslationMiddleware
from dotenv import load_dotenv

_ENV_PATH = Path(__file__).parent / ".env"
if not _ENV_PATH.exists():
    print(f"⚠️  AVISO: No se encontró .env en {_ENV_PATH}")
    print("   Ejecuta: python3 set_password.py")
load_dotenv(_ENV_PATH, override=True)

from routes.app.system import router as system_router
from routes.modpacks.modpacks import router as modpacks_router, upload_router
from routes.modpacks.mod_files import router as mod_files_router, format_router as config_format_router
from routes.mods.mods import router as mods_router
from routes.worlds.worlds import router as worlds_router
from routes.modpacks.logs import router as logs_router
from routes.server.firewall import router as firewall_router
from routes.modpacks.modloader import router as modloader_router
from routes.modpacks.create_server import router as create_server_router
from routes.modpacks.modpack_install import router as modpack_install_router
from routes.mods.mod_search import router as mod_search_router
from routes.mods.mod_updates import router as mod_updates_router
from routes.modpacks.client_pack import router as client_pack_router
from routes.server.pregen import router as pregen_router
from routes.modpacks.modpack_update import router as modpack_update_router
from routes.app.activity import router as activity_router
from routes.players.players import router as players_router
from routes.server.server import router as server_router
from routes.accounts.auth import router as auth_router, verify_token, token_from_request
from routes.accounts.users import router as users_router
from routes.app.config_admin import router as config_admin_router
from routes.server.automation import router as automation_router
from routes.worlds.backups import router as backups_router
from routes.app.phonebox import router as phonebox_router
from services.app.lifecycle import shutdown_event
from services.server.process import notify_app_shutdown
from services.app import activity, auto_update, phonebox
from services.accounts import permissions
from services.server import scheduler
from services.app.startup_cleanup import run_startup_cleanup
from services.app.secure_files import harden_secret_files
from services.app.uploads import max_upload_bytes
from app_constants import MAX_UPLOAD_MB
from version import APP_VERSION

# ── Middleware de autenticación ────────────────────────────────────────────────

PUBLIC_PATHS = {"/", "/api/auth/login", "/api/auth/login/2fa", "/api/auth/logout", "/api/auth/verify"}

# Cabeceras que el navegador aplica a todo: el panel no se puede meter en un
# <iframe> de otra web (clickjacking), no adivina tipos de archivo y no manda
# la URL del panel a las webs de mods que se abren desde él.
#
# frame-ancestors: el propio panel y PhoneBox, que muestra el panel dentro de
# su app del móvil (http://appassets.androidplatform.net es una dirección que
# solo existe dentro de esa app, nunca en la red). Cualquier otra web sigue
# sin poder enmarcarlo. X-Frame-Options no se manda: no admite excepciones, y
# los navegadores que entienden frame-ancestors lo ignoran de todas formas.
#
# script-src 'self': solo se ejecuta JavaScript servido desde /static. Si algún
# día se cuela HTML ajeno sin escapar (nombre de un mod, línea de chat...),
# un <script> o un onerror= metido ahí no llega a ejecutarse. Por eso no hay
# scripts ni manejadores on*= en línea en el HTML (ver static/js/app/theme_boot.js).
FRAME_ANCESTORS = "frame-ancestors 'self' http://appassets.androidplatform.net"
SECURITY_HEADERS = {
    "Content-Security-Policy": f"{FRAME_ANCESTORS}; script-src 'self'; object-src 'none'; base-uri 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await self._authorize(request, call_next)
        if request.url.path in ("/docs", "/redoc"):
            # La documentación interactiva de FastAPI usa scripts en línea y de
            # un CDN: con la política estricta se quedaría en blanco.
            response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        # index.html pide el CSS/JS con ?v=<arranque> (routes/app/system.py), que
        # cambia en cada reinicio o actualización: con esa versión el
        # navegador puede guardarlos sin volver a preguntar, y una versión
        # nueva se pide sola porque la URL ya es otra.
        if (request.url.path.startswith("/static/") and "v" in request.query_params
                and response.status_code == 200):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response

    async def _authorize(self, request: Request, call_next):
        path = request.url.path

        # Dejar pasar rutas públicas y archivos estáticos (CSS/JS/iconos)
        # /i18n/: las traducciones hacen falta ya en la pantalla de login.
        if (path in PUBLIC_PATHS or path.startswith("/static/") or path.startswith("/icon/")
                or path.startswith("/i18n/")):
            return await call_next(request)

        # PhoneBox no tiene sesión: esas rutas piden su propia clave y solo
        # aceptan la red local (routes/app/phonebox.py).
        if path.startswith("/api/phonebox/"):
            return await call_next(request)

        # La sesión llega en la cookie (también en EventSource y descargas,
        # que el navegador manda solas) o en una cabecera Authorization.
        token = token_from_request(request)
        user_info = verify_token(token) if token else None
        if not user_info:
            return JSONResponse({"detail": i18n.translate_message("No autorizado", i18n.request_lang(request))},
                                status_code=401)

        request.state.user = user_info["sub"]
        request.state.role = user_info["role"]

        if not permissions.allowed(request.state.role, request.method, path):
            return JSONResponse({"detail": i18n.translate_message(permissions.LIMITED_DENIED_MESSAGE,
                                                                  i18n.request_lang(request))},
                                status_code=403)

        # Starlette guarda el cuerpo de una subida en un temporal ANTES de que
        # llegue al endpoint: si el navegador ya avisa de que se pasa del
        # límite, se corta aquí sin escribir nada (el margen cubre los
        # separadores del formulario multipart).
        content_length = request.headers.get("content-length", "")
        if content_length.isdigit() and int(content_length) > max_upload_bytes() + 1024 * 1024:
            return JSONResponse(
                {"detail": i18n.translate_message(
                    f"El archivo supera el límite de subida de {MAX_UPLOAD_MB} MB "
                    "(se puede cambiar en Configuración → Constantes → Subidas)", i18n.request_lang(request))},
                status_code=413,
            )

        response = await call_next(request)
        try:
            activity.record_request(request, response.status_code)
        except Exception:  # noqa: BLE001 - el registro nunca rompe la petición
            pass
        return response


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Instalaciones anteriores a la 2.0 crearon .env/users.json con 644.
    tightened = harden_secret_files()
    if tightened:
        print(f"🔒 Permisos ajustados a 600 (solo el dueño puede leerlos): {', '.join(tightened)}")
    auto_update.start()
    auto_update.start_health_check()
    scheduler.start()
    phonebox.start()
    yield
    scheduler.stop()
    # Uvicorn llega aquí DESPUÉS de esperar a que las conexiones se cierren
    # solas (ver timeout_graceful_shutdown más abajo): para entonces los
    # streams SSE de consola/sysmon ya se cortaron por esa espera (o fueron
    # cancelados a la fuerza al agotarse el timeout). Esto solo limpia el
    # estado en memoria antes de que el proceso termine.
    shutdown_event.set()
    notify_app_shutdown()


app = FastAPI(title="Server Deployer for Minecraft", version=APP_VERSION, lifespan=lifespan)
# Orden: Auth (fuera) → gzip → traducción de mensajes (dentro, sin comprimir).
app.add_middleware(MessageTranslationMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(AuthMiddleware)
# Las fuentes de static/fonts/: sin esto algunos sistemas las sirven como
# application/octet-stream.
mimetypes.add_type("font/woff2", ".woff2")
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
app.mount("/icon", StaticFiles(directory=Path(__file__).parent / "icon"), name="icon")

app.include_router(auth_router)
app.include_router(users_router)
app.include_router(config_admin_router)
app.include_router(system_router)
app.include_router(modpacks_router)
app.include_router(mod_files_router)
app.include_router(config_format_router)
app.include_router(mods_router)
app.include_router(worlds_router)
app.include_router(logs_router)
app.include_router(modloader_router)
app.include_router(create_server_router)
app.include_router(modpack_install_router)
app.include_router(mod_search_router)
app.include_router(mod_updates_router)
app.include_router(client_pack_router)
app.include_router(pregen_router)
app.include_router(modpack_update_router)
app.include_router(activity_router)
app.include_router(upload_router)
app.include_router(firewall_router)
app.include_router(players_router)
app.include_router(server_router)
app.include_router(automation_router)
app.include_router(backups_router)
app.include_router(phonebox_router)


if __name__ == "__main__":
    import uvicorn
    from config import DEFAULT_SERVERS_PATH, WEB_PORT

    print("Server Deployer for Minecraft arrancando...")

    run_startup_cleanup(WEB_PORT)

    print(f"Carpeta por defecto: {DEFAULT_SERVERS_PATH}")
    print(f"Accede desde tu red local en: http://<IP-DE-ESTE-EQUIPO>:{WEB_PORT}")

    # Los streams SSE de consola y del panel de sistema son bucles que nunca
    # terminan por sí solos: sin este límite bajo, `systemctl restart` (SIGTERM)
    # se queda esperando a que esas conexiones se cierren solas ANTES de que
    # el proceso llegue siquiera a enterarse del apagado (uvicorn espera esto
    # primero y solo después dispara el evento "shutdown" de la app — para
    # entonces ya es tarde para acortar la espera desde aquí). Pasado este
    # tiempo, uvicorn cancela las conexiones que sigan abiertas a la fuerza.
    uvicorn.run(app, host="0.0.0.0", port=WEB_PORT, reload=False, timeout_graceful_shutdown=3)

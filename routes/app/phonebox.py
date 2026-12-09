"""
routes/app/phonebox.py - Encender y parar desde un panel PhoneBox.

El widget de PhoneBox (en el móvil) no puede hablar con el panel: le pide a
PhoneBox, en el PC, que ejecute un atajo, y ese atajo llama aquí. Por eso
estas rutas no usan la sesión del panel (no hay nadie con sesión), sino una
clave propia, PHONEBOX_ACTION_KEY en el .env, en la cabecera X-PhoneBox-Key.

Defensas, además de la clave:
- Sin PHONEBOX_ACTION_KEY en el .env, las rutas no existen (404).
- Solo desde la red local o Tailscale: nunca a través del túnel de
  Cloudflare ni de otro proxy (esas peticiones llegan con sus cabeceras de
  reenvío y se rechazan aunque traigan la clave).
- Solo dos acciones: arrancar un servidor de la lista (por su posición en la
  lista que ya se mandó a PhoneBox, así que no llega ningún nombre ni ruta) y
  pararlo. Ni consola ni comandos.
- Una acción cada pocos segundos como mucho.
- Quedan en el registro de actividad como el usuario «PhoneBox».

Rutas:
- POST /api/phonebox/start  (form: index) → arrancar el servidor n.º index de la lista
- POST /api/phonebox/stop                 → parar el servidor en marcha
"""
import asyncio
import ipaddress
import secrets
import threading
import time

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import JSONResponse

from services.app import activity, phonebox
from services.app.utils import get_modpacks
from services.server import server_control

router = APIRouter(prefix="/api/phonebox", tags=["phonebox"])

ACTIVITY_USER = "PhoneBox"
MIN_SECONDS_BETWEEN_ACTIONS = 3
# Una clave mala como mucho cada segundo: probar claves a ciegas desde la red
# local no avanza. La buena pasa igual aunque justo antes llegara una mala.
MIN_SECONDS_BETWEEN_WRONG_KEYS = 1
_FORWARD_HEADERS = ("cf-connecting-ip", "cf-ray", "x-forwarded-for", "x-real-ip", "forwarded")
# Tailscale da direcciones de 100.64.0.0/10, que Python no cuenta como privadas.
_TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")

_rate_lock = threading.Lock()
_last_action = 0.0
_last_wrong_key = 0.0


def from_local_network(request: Request) -> bool:
    """¿Viene directamente de la red local, Tailscale o este mismo equipo (sin proxy de por medio)?"""
    if any(name in request.headers for name in _FORWARD_HEADERS):
        return False
    host = request.client.host if request.client else ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if getattr(address, "ipv4_mapped", None):
        address = address.ipv4_mapped
    if address.is_loopback or address in _TAILSCALE_NET:
        return True
    return address.is_private and not address.is_link_local and not address.is_unspecified


def check_request(request: Request) -> None:
    """404 si está apagado; 403 si no viene de la red local o la clave no es la buena; 429 si van demasiado seguidas."""
    global _last_action, _last_wrong_key
    expected = phonebox.load_settings()["action_key"]
    if not expected:
        raise HTTPException(status_code=404, detail="No encontrado")
    if not from_local_network(request):
        raise HTTPException(status_code=403, detail="Solo desde la red local")
    given = request.headers.get("x-phonebox-key", "")
    if not secrets.compare_digest(given.encode("utf-8"), expected.encode("utf-8")):
        with _rate_lock:
            now = time.monotonic()
            too_soon = now - _last_wrong_key < MIN_SECONDS_BETWEEN_WRONG_KEYS
            _last_wrong_key = now
        if too_soon:
            raise HTTPException(status_code=429, detail="Espera unos segundos")
        raise HTTPException(status_code=403, detail="Clave incorrecta")
    with _rate_lock:
        now = time.monotonic()
        if now - _last_action < MIN_SECONDS_BETWEEN_ACTIONS:
            raise HTTPException(status_code=429, detail="Espera unos segundos")
        _last_action = now


def _record(request: Request, action: str, modpack: str | None) -> None:
    activity.record(action, ACTIVITY_USER, {"modpack": modpack},
                    ip=request.client.host if request.client else None)


@router.post("/start")
def phonebox_start(request: Request, index: int = Form(...)):
    check_request(request)
    # La posición se busca en la lista que tiene el móvil (la última que se le
    # mandó), no en la de ahora: si desde entonces se ha instalado o borrado
    # un servidor, la misma posición sería otro distinto del que se tocó.
    servers = phonebox.sent_servers() or []
    if not 0 <= index < len(servers) or servers[index] not in get_modpacks():
        phonebox.set_message("Ese servidor ya no está en la lista")
        raise HTTPException(status_code=404, detail="Ese servidor ya no está en la lista")
    modpack = servers[index]
    try:
        server_control.start_server(modpack)
    except server_control.EulaRequiredError:
        # La EULA la acepta una persona en el panel, nunca un atajo.
        phonebox.set_message(f"{modpack}: hay que aceptar la EULA de Minecraft en el panel")
        return JSONResponse(status_code=409, content={"detail": "Hay que aceptar la EULA en el panel", "eula_required": True})
    except server_control.PendingModsError as e:
        # Igual que en el panel: no se fuerza desde aquí.
        phonebox.set_message(f"{modpack}: faltan mods por instalar a mano ({', '.join(e.pending)[:150]})")
        return JSONResponse(status_code=409, content={"detail": "Faltan mods por instalar a mano", "pending_mods": e.pending})
    except HTTPException as e:
        # «Ya hay un servidor en marcha» se ve tal cual; lo demás (p. ej. sin
        # script de arranque) lleva rutas del disco, que no salen al móvil.
        phonebox.set_message(str(e.detail) if e.status_code == 400
                             else f"{modpack}: no se ha podido arrancar (mira el panel)")
        raise
    _record(request, "server.start", modpack)
    phonebox.set_message(f"Arrancando {modpack}…", "ok")
    phonebox.wake()
    return JSONResponse({"success": True, "modpack": modpack})


@router.post("/stop")
async def phonebox_stop(request: Request):
    check_request(request)
    modpack = server_control.running_modpack()
    if modpack is None:
        phonebox.set_message("No hay ningún servidor en marcha")
        raise HTTPException(status_code=400, detail="No hay ningún servidor en marcha")
    phonebox.set_message(f"Parando {modpack}…", "ok")
    phonebox.wake()
    _record(request, "server.stop", modpack)
    graceful = await asyncio.to_thread(server_control.stop_server)
    phonebox.wake()
    return JSONResponse({"success": True, "graceful": graceful})

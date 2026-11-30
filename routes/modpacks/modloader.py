"""
routes/modpacks/modloader.py - Cambio de versión del modloader de un modpack.

Rutas:
- GET  /api/modpacks/{modpack}/modloader/versions       → loader/MC actuales + versiones disponibles
- GET  /api/modpacks/{modpack}/modloader/check/stream   → SSE: mods que dejarían de ser compatibles
- GET  /api/modpacks/{modpack}/modloader/install/stream → SSE: descarga e instala la versión elegida

Solo se puede cambiar entre versiones del MISMO tipo de loader detectado y la
MISMA versión de Minecraft del modpack — nunca de tipo de loader ni de MC.
"""
import asyncio
import json
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse

from config import DEFAULT_SERVERS_PATH
from services.modpacks.modpack import detect_modpack_version
from services.modpacks.modloader import (
    loader_key_from_display, get_available_versions, check_mod_compatibility,
    check_mod_compatibility_stream, install_loader_stream, LOADER_DISPLAY_NAMES,
)
from services.server import process as proc_module
from services.app.busy import BusyGuard
from routes.deps import valid_modpack

router = APIRouter(prefix="/api/modpacks", tags=["modloader"], dependencies=[Depends(valid_modpack)])


def _current_loader(modpack: str) -> tuple:
    info = detect_modpack_version(modpack)
    loader_key = loader_key_from_display(info.get("modloader"))
    if not loader_key:
        raise HTTPException(
            status_code=400,
            detail=f"No se detectó un modloader soportado (Forge/NeoForge/Fabric/Quilt) en este modpack."
        )
    mc_version = info.get("mc_version")
    if not mc_version:
        raise HTTPException(status_code=400, detail="No se pudo detectar la versión de Minecraft de este modpack.")
    return loader_key, mc_version, info.get("modloader_version")


@router.get("/{modpack}/modloader/versions")
def modloader_versions(modpack: str):
    loader_key, mc_version, current_version = _current_loader(modpack)
    try:
        available = get_available_versions(loader_key, mc_version)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"No se pudo consultar las versiones de {LOADER_DISPLAY_NAMES.get(loader_key, loader_key)}: {e}")

    return JSONResponse({
        "loader": loader_key,
        "loader_display": LOADER_DISPLAY_NAMES.get(loader_key, loader_key),
        "mc_version": mc_version,
        "current_version": current_version,
        "available": [v for v in available if v != current_version],
    })


@router.get("/{modpack}/modloader/check/stream")
def modloader_check_stream(modpack: str, version: str):
    """
    Revisa, con progreso en vivo, si los mods instalados siguen siendo
    compatibles con `version`. Con packs grandes leer y parsear cada jar
    tarda lo suyo, así que se cede progreso mod a mod en vez de dejar al
    usuario esperando una respuesta bloqueante sin feedback.
    """
    async def event_stream():
        try:
            loader_key, mc_version, current_version = _current_loader(modpack)
            async for event in check_mod_compatibility_stream(modpack, loader_key, version):
                yield "data: " + json.dumps(event) + "\n\n"
        except HTTPException as e:
            yield "data: " + json.dumps({"type": "error", "detail": e.detail}) + "\n\n"
        except Exception as e:
            yield "data: " + json.dumps({"type": "error", "detail": str(e)}) + "\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/{modpack}/modloader/install/stream")
def modloader_install_stream(modpack: str, version: str):
    """
    Antes de instalar, revalida todo lo que ya validó /check (por si cambió algo
    entre medio, p.ej. se agregó un mod). Como EventSource no puede leer el body
    de una respuesta de error, estas validaciones se emiten como evento SSE
    "error" en vez de HTTPException, para que el motivo llegue al usuario.
    """
    async def event_stream():
        try:
            loader_key, mc_version, current_version = _current_loader(modpack)

            with proc_module.mc_process_lock:
                server_running = proc_module.mc_process is not None and proc_module.mc_process.poll() is None
            if server_running:
                yield "data: " + json.dumps({"type": "error", "detail": "Para el servidor antes de cambiar la versión del modloader."}) + "\n\n"
                return

            try:
                available = await asyncio.to_thread(get_available_versions, loader_key, mc_version)
            except Exception as e:
                yield "data: " + json.dumps({"type": "error", "detail": f"No se pudo consultar las versiones disponibles: {e}"}) + "\n\n"
                return
            if version not in available:
                yield "data: " + json.dumps({
                    "type": "error",
                    "detail": f"{version} no es una versión de {LOADER_DISPLAY_NAMES.get(loader_key, loader_key)} válida para MC {mc_version}.",
                }) + "\n\n"
                return

            incompatible = check_mod_compatibility(modpack, loader_key, version)
            if incompatible:
                names = ", ".join(m["display_name"] for m in incompatible)
                yield "data: " + json.dumps({
                    "type": "error",
                    "detail": f"No se puede cambiar a la versión {version}: dejarían de ser compatibles: {names}.",
                }) + "\n\n"
                return

            with BusyGuard(f"instalando {LOADER_DISPLAY_NAMES.get(loader_key, loader_key)} {version} en '{modpack}'"):
                async for event in install_loader_stream(modpack, loader_key, mc_version, version):
                    yield "data: " + json.dumps(event) + "\n\n"
        except HTTPException as e:
            yield "data: " + json.dumps({"type": "error", "detail": e.detail}) + "\n\n"
        except Exception as e:
            yield "data: " + json.dumps({"type": "error", "detail": str(e)}) + "\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

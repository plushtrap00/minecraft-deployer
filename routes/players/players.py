"""
routes/players/players.py - Endpoints de gestión global de jugadores.

Rutas:
- GET    /api/players                  → todos los archivos de jugadores
- GET    /api/players/head/{name}      → cabeza del jugador (PNG, con caché)
- POST   /api/players/op               → añadir op
- DELETE /api/players/op/{name}        → quitar op
- POST   /api/players/whitelist        → añadir a whitelist
- DELETE /api/players/whitelist/{name} → quitar de whitelist
- POST   /api/players/ban              → banear jugador
- DELETE /api/players/ban/{name}       → desbanear jugador
- POST   /api/players/ban-ip           → banear IP
- DELETE /api/players/ban-ip/{ip}      → desbanear IP
- POST   /api/players/sync             → sincronizar a todos los modpacks
- GET    /api/players/activity         → cuándo se juega: mapa de calor, racha y resumen de la semana
"""
import datetime
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from services.players import sessions

from services.players.players import (
    ensure_global_dir, read_global_file, write_global_file,
    find_player, sync_to_all_modpacks, send_console_if_running,
    validate_player_name, validate_ip, sanitize_reason,
    resolve_player, fill_missing_uuids, PlayerLookupError,
    PLAYER_FILES, PROFILE_FILES,
)

from services.modpacks.visuals import player_head

router = APIRouter(prefix="/api/players", tags=["players"])


def _resolve(name: str) -> dict:
    """UUID y nombre exacto de la cuenta, o error 400/502 legible."""
    try:
        return resolve_player(name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except PlayerLookupError as e:
        raise HTTPException(status_code=502, detail=str(e))


def _save(fname: str, data: list) -> list:
    """Guarda el archivo global (completando UUID que falten) y lo sincroniza."""
    if fname in PROFILE_FILES:
        fill_missing_uuids(data)
    write_global_file(fname, data)
    synced, _ = sync_to_all_modpacks(fname, data)
    return synced


@router.get("/head/{name}")
def get_player_head(name: str, uuid: str | None = None):
    """Cara del jugador (32 px) para las listas del panel. Se guarda en
    .global/heads/; 404 si no se puede conseguir y el panel pone una genérica."""
    try:
        name = validate_player_name(name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    data = player_head(name, uuid)
    if not data:
        raise HTTPException(status_code=404, detail="No se pudo conseguir la cabeza del jugador")
    return Response(data, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@router.get("")
def get_all_players():
    ensure_global_dir()
    return JSONResponse({
        "ops": read_global_file("ops.json"),
        "whitelist": read_global_file("whitelist.json"),
        "banned_players": read_global_file("banned-players.json"),
        "banned_ips": read_global_file("banned-ips.json"),
    })


@router.post("/op")
def add_op(request: Request, name: str = Form(...), level: int = Form(4)):
    request.state.activity_params = {"name": name}
    try:
        name = validate_player_name(name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    data = read_global_file("ops.json")
    if find_player(data, name) != -1:
        raise HTTPException(status_code=400, detail=f"{name} ya es op")
    player = _resolve(name)
    name = player["name"]
    data.append({"uuid": player["uuid"], "name": name, "level": level, "bypassesPlayerLimit": False})
    synced = _save("ops.json", data)
    send_console_if_running("__all__", [f"op {name}"])
    return JSONResponse({"success": True, "synced": synced})


@router.delete("/op/{name}")
def remove_op(name: str):
    try:
        name = validate_player_name(name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    data = read_global_file("ops.json")
    idx = find_player(data, name)
    if idx == -1:
        raise HTTPException(status_code=404, detail=f"{name} no es op")
    data.pop(idx)
    synced = _save("ops.json", data)
    send_console_if_running("__all__", [f"deop {name}"])
    return JSONResponse({"success": True, "synced": synced})


@router.post("/whitelist")
def add_whitelist(request: Request, name: str = Form(...)):
    request.state.activity_params = {"name": name}
    try:
        name = validate_player_name(name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    data = read_global_file("whitelist.json")
    if find_player(data, name) != -1:
        raise HTTPException(status_code=400, detail=f"{name} ya está en la whitelist")
    player = _resolve(name)
    name = player["name"]
    data.append({"uuid": player["uuid"], "name": name})
    synced = _save("whitelist.json", data)
    send_console_if_running("__all__", [f"whitelist add {name}"])
    return JSONResponse({"success": True, "synced": synced})


@router.delete("/whitelist/{name}")
def remove_whitelist(name: str):
    try:
        name = validate_player_name(name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    data = read_global_file("whitelist.json")
    idx = find_player(data, name)
    if idx == -1:
        raise HTTPException(status_code=404, detail=f"{name} no está en la whitelist")
    data.pop(idx)
    synced = _save("whitelist.json", data)
    send_console_if_running("__all__", [f"whitelist remove {name}"])
    return JSONResponse({"success": True, "synced": synced})


@router.post("/ban")
def ban_player(request: Request, name: str = Form(...), reason: str = Form("Banned by admin")):
    request.state.activity_params = {"name": name}
    try:
        name = validate_player_name(name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    reason = sanitize_reason(reason)
    data = read_global_file("banned-players.json")
    if find_player(data, name) != -1:
        raise HTTPException(status_code=400, detail=f"{name} ya está baneado")
    player = _resolve(name)
    name = player["name"]
    data.append({
        "uuid": player["uuid"],
        "name": name,
        "created": datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S +0000"),
        "source": "Deployer",
        "expires": "forever",
        "reason": reason,
    })
    synced = _save("banned-players.json", data)
    send_console_if_running("__all__", [f"ban {name} {reason}"])
    return JSONResponse({"success": True, "synced": synced})


@router.delete("/ban/{name}")
def unban_player(name: str):
    try:
        name = validate_player_name(name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    data = read_global_file("banned-players.json")
    idx = find_player(data, name)
    if idx == -1:
        raise HTTPException(status_code=404, detail=f"{name} no está baneado")
    data.pop(idx)
    synced = _save("banned-players.json", data)
    send_console_if_running("__all__", [f"pardon {name}"])
    return JSONResponse({"success": True, "synced": synced})


@router.post("/ban-ip")
def ban_ip(request: Request, ip: str = Form(...), reason: str = Form("Banned by admin")):
    request.state.activity_params = {"ip": ip}
    try:
        ip = validate_ip(ip)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    reason = sanitize_reason(reason)
    data = read_global_file("banned-ips.json")
    if any(e.get("ip") == ip for e in data):
        raise HTTPException(status_code=400, detail=f"{ip} ya está baneada")
    data.append({
        "ip": ip,
        "created": datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S +0000"),
        "source": "Deployer",
        "expires": "forever",
        "reason": reason,
    })
    synced = _save("banned-ips.json", data)
    send_console_if_running("__all__", [f"ban-ip {ip} {reason}"])
    return JSONResponse({"success": True, "synced": synced})


@router.delete("/ban-ip/{ip}")
def unban_ip(ip: str):
    try:
        ip = validate_ip(ip)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    data = read_global_file("banned-ips.json")
    idx = next((i for i, e in enumerate(data) if e.get("ip") == ip), -1)
    if idx == -1:
        raise HTTPException(status_code=404, detail=f"{ip} no está baneada")
    data.pop(idx)
    synced = _save("banned-ips.json", data)
    send_console_if_running("__all__", [f"pardon-ip {ip}"])
    return JSONResponse({"success": True, "synced": synced})


@router.post("/sync")
def sync_all():
    """Fuerza la sincronización de todos los archivos globales a todos los modpacks."""
    results = {}
    skipped = []
    for fname in PLAYER_FILES:
        data = read_global_file(fname)
        # Las entradas que el panel guardaba antes sin UUID se completan
        # aquí: Minecraft las ignora mientras no lo tengan.
        if fname in PROFILE_FILES and fill_missing_uuids(data):
            write_global_file(fname, data)
        synced, skipped = sync_to_all_modpacks(fname, data)
        results[fname] = synced
    warning = None
    if skipped:
        warning = (
            f"El servidor '{skipped[0]}' estaba activo y no se sincronizó "
            "para no interrumpirlo. Usa los comandos de consola en su lugar."
        )
    return JSONResponse({"success": True, "results": results, "warning": warning})


@router.get("/activity")
def players_activity(weeks: int = 8, modpack: str = ""):
    """Mapa de calor de las últimas `weeks` semanas, racha y resumen de 7 días."""
    weeks = max(1, min(weeks, 52))
    target = modpack or None
    return JSONResponse({
        "heatmap": sessions.heatmap(days=weeks * 7, modpack=target),
        "streak": sessions.streak(modpack=target),
        "week": sessions.week_summary(modpack=target),
        "modpacks": sorted({record["m"] for record in sessions.all_sessions()}),
    })

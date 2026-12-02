"""
routes/modpacks/editor_common.py - Lo que comparten las rutas del editor de
archivos (config de mods, KubeJS y archivos de mundo): qué se devuelve al
abrir un archivo y cómo se guarda o se deshace, con las mismas comprobaciones
en los tres sitios (ver services/modpacks/config_files.py).
"""
import json
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from services.modpacks.config_files import (
    SaveConflict, SaveInvalid, ChangeError, save_file, undo_file, mtime_token, has_backup,
    read_text, document,
)


def server_running(modpack: str) -> bool:
    from services.server.server_control import running_modpack
    return running_modpack() == modpack


def editor_payload(modpack: str, area: str, rel: str, full_path: Path) -> dict:
    """Texto, formulario y la «versión» en disco (para avisar si cambia mientras se edita)."""
    text = read_text(full_path)
    return {"content": text, "path": rel, "mtime": mtime_token(full_path),
            "form": document(full_path, text), "has_backup": has_backup(modpack, area, rel)}


def save_response(modpack: str, area: str, rel: str, full_path: Path, content: str | None,
                  changes: str | None, mtime: str, force: bool) -> JSONResponse:
    """
    Guarda el texto entero (content) o los valores cambiados en el formulario
    (changes, JSON {id: valor}). 409 si el archivo cambió desde que se abrió,
    400 si el resultado no sería válido o algún valor no vale.
    """
    parsed_changes = None
    if changes is not None:
        try:
            parsed_changes = json.loads(changes)
        except ValueError:
            parsed_changes = None
        if not isinstance(parsed_changes, dict):
            raise HTTPException(status_code=400, detail="Cambios no válidos")
    elif content is None:
        raise HTTPException(status_code=400, detail="Falta el contenido")
    try:
        result = save_file(modpack, area, rel, full_path, content=content, changes=parsed_changes,
                           expected_mtime=mtime, force=force)
    except SaveConflict:
        return JSONResponse(status_code=409, content={
            "detail": "El archivo ha cambiado en el disco desde que lo abriste", "conflict": True})
    except SaveInvalid as e:
        error = e.error
        if error.get("line"):
            detail = f"No se ha guardado: el archivo quedaría mal en la línea {error['line']} ({error['message']})"
        else:
            detail = f"No se ha guardado: el archivo quedaría mal ({error['message']})"
        return JSONResponse(status_code=400, content={
            "detail": detail, "line": error.get("line"), "technical": error.get("technical", "")})
    except ChangeError as e:
        return JSONResponse(status_code=400, content={
            "detail": "Hay valores que no son válidos", "field_errors": e.errors})
    result["form"] = document(full_path, result["content"])
    result["success"] = True
    result["server_running"] = server_running(modpack)
    return JSONResponse(result)


def undo_response(modpack: str, area: str, rel: str, full_path: Path) -> JSONResponse:
    try:
        result = undo_file(modpack, area, rel, full_path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="No hay ningún guardado que deshacer")
    result["form"] = document(full_path, result["content"])
    result["success"] = True
    result["server_running"] = server_running(modpack)
    return JSONResponse(result)

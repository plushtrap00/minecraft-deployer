"""
routes/modpacks/mod_files.py - Editor de archivos de configuración de mods (config/) y
de scripts de KubeJS (kubejs/).

Rutas:
- GET       /api/modpacks/{modpack}/configs
- GET       /api/modpacks/{modpack}/configs/search
- GET/POST  /api/modpacks/{modpack}/config-file
- POST      /api/modpacks/{modpack}/config-file/undo
- GET       /api/modpacks/{modpack}/kubejs
- GET/POST/DELETE /api/modpacks/{modpack}/kubejs-file
- POST      /api/modpacks/{modpack}/kubejs-file/undo
- POST      /api/modpacks/{modpack}/kubejs-new
- POST      /api/modpacks/{modpack}/kubejs-move
- GET       /api/modpacks/{modpack}/kubejs/download
- POST      /api/config-format/parse, /api/config-format/apply (sin modpack)
"""
import re
from typing import Annotated
import json
import shutil
import asyncio
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from config import DEFAULT_SERVERS_PATH
from services.app.utils import get_kubejs_files, invalidate_kubejs_cache
from services.modpacks.config_files import config_tree, file_notes, root_dir, root_label, search_configs
from services.modpacks.config_formats import parse_document, apply_changes, ChangeError

from routes.deps import valid_modpack, modpack_path, attachment_headers, file_inside
from routes.modpacks.editor_common import editor_payload, save_response, undo_response


router = APIRouter(prefix="/api/modpacks", tags=["mod-files"], dependencies=[Depends(valid_modpack)])
format_router = APIRouter(prefix="/api/config-format", tags=["mod-files"])


# ── Archivos de config ─────────────────────────────────────────────────────────
# root: "config" (config/), "serverconfig" (la del mundo activo, que en Forge
# manda sobre config/) o "defaultconfigs" (plantillas para mundos nuevos).

def _config_path(modpack: str, root: str, path: str):
    try:
        directory = root_dir(modpack, root)
    except ValueError:
        raise HTTPException(status_code=400, detail="Carpeta de config no válida")
    return file_inside(directory, path)


@router.get("/{modpack}/configs")
def get_mod_config_list(modpack: str):
    return JSONResponse(config_tree(modpack))


@router.get("/{modpack}/configs/search")
def search_mod_configs(modpack: str, q: str):
    if len(q.strip()) < 2:
        raise HTTPException(status_code=400, detail="Escribe al menos 2 letras para buscar")
    return JSONResponse(search_configs(modpack, q))


@router.get("/{modpack}/config-file")
def get_config_file(modpack: str, path: str, root: str = "config"):
    full_path = _config_path(modpack, root, path)
    payload = editor_payload(modpack, root, path, full_path)
    payload["root"] = root
    payload["notes"] = file_notes(modpack, root, path)
    return JSONResponse(payload)


@router.post("/{modpack}/config-file")
def save_config_file(request: Request, modpack: str, path: str = Form(...), content: Annotated[str | None, Form()] = None,
                     root: Annotated[str, Form()] = "config", changes: Annotated[str | None, Form()] = None,
                     mtime: Annotated[str, Form()] = "", force: Annotated[bool, Form()] = False):
    full_path = _config_path(modpack, root, path)
    request.state.activity_detail = root_label(modpack, root) + "/" + path
    return save_response(modpack, root, path, full_path, content, changes, mtime, force)


@router.post("/{modpack}/config-file/undo")
def undo_config_file(request: Request, modpack: str, path: str = Form(...), root: Annotated[str, Form()] = "config"):
    full_path = _config_path(modpack, root, path)
    request.state.activity_detail = root_label(modpack, root) + "/" + path
    return undo_response(modpack, root, path, full_path)


# ── Formulario sin archivo de por medio ──────────────────────────────────────
# Al pasar de texto plano a formulario (y al revés) el editor manda lo que
# tiene escrito: no cambian nada en el disco.

@format_router.post("/parse")
def parse_config_text(filename: str = Form(...), content: Annotated[str, Form()] = ""):
    return JSONResponse(parse_document(filename, content))


@format_router.post("/apply")
def apply_config_changes(filename: str = Form(...), content: Annotated[str, Form()] = "", changes: Annotated[str, Form()] = "{}"):
    try:
        parsed = json.loads(changes)
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="Cambios no válidos")
    try:
        return JSONResponse({"content": apply_changes(filename, content, parsed)})
    except ChangeError as e:
        return JSONResponse(status_code=400, content={"detail": "Hay valores que no son válidos", "field_errors": e.errors})


# ── KubeJS ─────────────────────────────────────────────────────────────────────

@router.get("/{modpack}/kubejs")
def get_kubejs_list(modpack: str):
    kjs_dir = DEFAULT_SERVERS_PATH / modpack / "kubejs"
    exists = kjs_dir.exists()
    return JSONResponse({"exists": exists, "groups": get_kubejs_files(modpack) if exists else {}})


@router.get("/{modpack}/kubejs-file")
def get_kubejs_file(modpack: str, path: str):
    full_path = file_inside(DEFAULT_SERVERS_PATH / modpack / "kubejs", path)
    return JSONResponse(editor_payload(modpack, "kubejs", path, full_path))


@router.post("/{modpack}/kubejs-new")
def create_kubejs_file(
    modpack: str,
    subfolder: str = Form(...),
    filename: str = Form(...),
):
    kjs_dir = DEFAULT_SERVERS_PATH / modpack / "kubejs"
    if not kjs_dir.exists():
        raise HTTPException(status_code=404, detail="Este modpack no tiene carpeta kubejs/")
    # Con longitud máxima: un nombre enorme daba «File name too long» (error 500).
    if not re.match(r'^[\w.\-]{1,100}$', filename):
        raise HTTPException(status_code=400, detail="Nombre de archivo inválido (solo letras, números, _, -, .)")
    if subfolder == '__root__':
        rel_path = filename
    else:
        if not re.match(r'^[\w\-/]{1,200}$', subfolder):
            raise HTTPException(status_code=400, detail="Ruta de carpeta inválida")
        rel_path = subfolder.strip('/') + '/' + filename
    full_path = DEFAULT_SERVERS_PATH / modpack / "kubejs" / rel_path
    base = (DEFAULT_SERVERS_PATH / modpack / "kubejs").resolve()
    try:
        full_path.resolve().relative_to(base)
    except ValueError:
        raise HTTPException(status_code=403, detail="Ruta no permitida")
    if full_path.exists():
        raise HTTPException(status_code=400, detail=f"{filename} ya existe en esa carpeta")
    full_path.parent.mkdir(parents=True, exist_ok=True)
    full_path.write_text('', encoding='utf-8')
    invalidate_kubejs_cache(modpack)
    return JSONResponse({"success": True, "path": rel_path.replace('\\', '/')})


@router.post("/{modpack}/kubejs-file")
def save_kubejs_file(modpack: str, path: str = Form(...), content: Annotated[str | None, Form()] = None,
                     changes: Annotated[str | None, Form()] = None, mtime: Annotated[str, Form()] = "", force: Annotated[bool, Form()] = False):
    full_path = file_inside(DEFAULT_SERVERS_PATH / modpack / "kubejs", path)
    return save_response(modpack, "kubejs", path, full_path, content, changes, mtime, force)


@router.post("/{modpack}/kubejs-file/undo")
def undo_kubejs_file(modpack: str, path: str = Form(...)):
    full_path = file_inside(DEFAULT_SERVERS_PATH / modpack / "kubejs", path)
    return undo_response(modpack, "kubejs", path, full_path)


@router.delete("/{modpack}/kubejs-file")
def delete_kubejs_file(modpack: str, path: str):
    kjs_dir = DEFAULT_SERVERS_PATH / modpack / "kubejs"
    if not kjs_dir.exists():
        raise HTTPException(status_code=404, detail="Este modpack no tiene carpeta kubejs/")
    base = kjs_dir.resolve()
    full_path = kjs_dir / path
    try:
        full_path.resolve().relative_to(base)
    except ValueError:
        raise HTTPException(status_code=403, detail="Ruta no permitida")
    if not full_path.exists() or not full_path.is_file():
        raise HTTPException(status_code=404, detail="Archivo no encontrado")
    full_path.unlink()
    invalidate_kubejs_cache(modpack)
    return JSONResponse({"success": True})


@router.post("/{modpack}/kubejs-move")
def move_kubejs_file(modpack: str, from_path: str = Form(...), to_path: str = Form(...)):
    """Mueve y/o renombra un archivo dentro de kubejs/ (mismo endpoint para ambos: un
    renombrado es solo un move con la misma carpeta y otro nombre de archivo)."""
    kjs_dir = DEFAULT_SERVERS_PATH / modpack / "kubejs"
    if not kjs_dir.exists():
        raise HTTPException(status_code=404, detail="Este modpack no tiene carpeta kubejs/")
    base = kjs_dir.resolve()

    src = kjs_dir / from_path
    dest = kjs_dir / to_path
    try:
        src.resolve().relative_to(base)
        dest.resolve().relative_to(base)
    except ValueError:
        raise HTTPException(status_code=403, detail="Ruta no permitida")

    if not src.exists() or not src.is_file():
        raise HTTPException(status_code=404, detail="Archivo de origen no encontrado")
    if not re.match(r'^[\w.\-]{1,100}$', dest.name) or len(to_path) > 300:
        raise HTTPException(status_code=400, detail="Nombre de archivo destino inválido (solo letras, números, _, -, .)")
    if dest.exists():
        raise HTTPException(status_code=400, detail=f"Ya existe un archivo en {to_path}")

    dest.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dest)
    invalidate_kubejs_cache(modpack)
    return JSONResponse({"success": True, "path": str(dest.relative_to(kjs_dir)).replace('\\', '/')})


@router.get("/{modpack}/kubejs/download")
async def download_kubejs(modpack: str):
    import os
    import tempfile

    base = modpack_path(modpack)

    kjs_dir = base / "kubejs"
    if not kjs_dir.exists():
        raise HTTPException(status_code=404, detail="Este modpack no tiene carpeta kubejs/")

    # Carpeta temporal única por request (tempfile.mkdtemp): nunca colisiona con
    # otra descarga concurrente y se borra entera en el finally de abajo, así
    # que no quedan zips viejos acumulándose en /tmp. Mismo patrón que ya usa
    # la descarga de mundos (worlds/{world_name}/download).
    tmp_dir = tempfile.mkdtemp()
    try:
        archive_base = os.path.join(tmp_dir, "kubejs")
        archive_path = await asyncio.to_thread(
            lambda: shutil.make_archive(archive_base, "zip", root_dir=str(base), base_dir="kubejs")
        )
    except Exception as e:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=str(e))

    def iter_and_cleanup():
        try:
            with open(archive_path, "rb") as f:
                while chunk := f.read(65536):
                    yield chunk
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    return StreamingResponse(
        iter_and_cleanup(),
        media_type="application/zip",
        headers=attachment_headers(f"{modpack}-kubejs.zip"),
    )

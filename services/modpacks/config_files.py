"""
services/modpacks/config_files.py - Los archivos de configuración de un modpack
y cómo se guardan desde el editor del panel.

- Dónde hay config: config/ (la de siempre), <mundo activo>/serverconfig/ (la
  que manda en Forge para la config de servidor: si un archivo está en las dos,
  se usa la del mundo) y defaultconfigs/ (plantillas que se copian a cada
  mundo nuevo).
- config_tree(): el árbol para la pestaña, con etiquetas por archivo: solo de
  cliente (en el servidor no hace nada), anulado por el de serverconfig/, o un
  «aviso de que se ha movido» (archivos que solo tienen comentarios).
- save_file(): guarda comprobando que nadie lo ha cambiado desde que se abrió,
  que el texto nuevo sigue siendo válido y dejando una copia de lo anterior
  para poder deshacer (undo_file()).
- search_configs(): buscar un texto dentro de todos los archivos de config.
"""
from __future__ import annotations

import re
from pathlib import Path

from config import DEFAULT_SERVERS_PATH
from services.app.secure_files import atomic_write_text
from services.app.utils import get_mod_configs, _tree_signature
from services.modpacks.config_formats import validate_change, parse_document, apply_changes, ChangeError

SEARCH_MAX_MATCHES = 300
SEARCH_MAX_PER_FILE = 8
SEARCH_MAX_FILE_BYTES = 1024 * 1024
EXTRA_ROOTS = ("serverconfig", "defaultconfigs")

_extra_cache: dict = {}  # (modpack, root) -> (firma, archivos)


class SaveConflict(Exception):
    """El archivo ha cambiado en el disco desde que se abrió en el editor."""


class SaveInvalid(Exception):
    def __init__(self, error: dict):
        super().__init__(error.get("message", ""))
        self.error = error


def level_name(modpack: str) -> str:
    from services.modpacks.modpack import parse_server_properties
    return parse_server_properties(modpack).get("level-name", "world") or "world"


def root_dir(modpack: str, root: str) -> Path:
    """Carpeta de cada sitio donde hay config (ValueError si no es uno conocido)."""
    base = DEFAULT_SERVERS_PATH / modpack
    if root == "config":
        return base / "config"
    if root == "defaultconfigs":
        return base / "defaultconfigs"
    if root == "serverconfig":
        return base / level_name(modpack) / "serverconfig"
    raise ValueError(root)


def root_label(modpack: str, root: str) -> str:
    if root == "serverconfig":
        return level_name(modpack) + "/serverconfig"
    return root


# ── Árbol con etiquetas ──────────────────────────────────────────────────────

_CLIENT_RE = re.compile(r"(^|[-_.])client([-_.]|$)", re.I)


def is_client_file(rel: str) -> bool:
    """Config de cliente (el nombre lo dice: «-client.toml», «client.json5»...)."""
    stem = rel.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return bool(_CLIENT_RE.search(stem))


def is_stub(path: Path) -> bool:
    """Un archivo sin nada más que comentarios (p. ej. «File has moved!» de FTB)."""
    try:
        if path.stat().st_size > 4096:
            return False
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    for line in text.splitlines():
        line = line.strip().lstrip("﻿")
        if line and not line.startswith(("#", "//", ";")):
            return False
    return True


def _list_files(directory: Path) -> list:
    from config import CONFIG_EXTENSIONS
    if not directory.is_dir():
        return []
    return sorted(
        p.relative_to(directory).as_posix()
        for p in directory.rglob("*")
        if p.is_file() and p.suffix.lower() in CONFIG_EXTENSIONS
    )


def _extra_files(modpack: str, root: str) -> list:
    directory = root_dir(modpack, root)
    if not directory.is_dir():
        return []
    signature = (str(directory), _tree_signature(directory))
    cached = _extra_cache.get((modpack, root))
    if cached and cached[0] == signature:
        return cached[1]
    files = _list_files(directory)
    _extra_cache[(modpack, root)] = (signature, files)
    return files


def config_tree(modpack: str) -> dict:
    mods = get_mod_configs(modpack)
    roots = {}
    tags: dict = {}
    server_dir = root_dir(modpack, "serverconfig")
    for root in EXTRA_ROOTS:
        files = _extra_files(modpack, root)
        if files:
            roots[root] = {"label": root_label(modpack, root), "files": files}
    server_files = set(roots.get("serverconfig", {}).get("files", []))
    for root in EXTRA_ROOTS:
        for rel in roots.get(root, {}).get("files", []):
            if is_stub(root_dir(modpack, root) / rel):
                tags.setdefault(f"{root}:{rel}", []).append("stub")
    for files in mods.values():
        for rel in files:
            key_tags = []
            if is_client_file(rel):
                key_tags.append("client")
            if rel in server_files and "stub" not in tags.get(f"serverconfig:{rel}", []):
                key_tags.append("overridden")
            if key_tags:
                tags[f"config:{rel}"] = key_tags
    return {"mods": mods, "roots": roots, "tags": tags, "world": level_name(modpack),
            "serverconfig_dir": server_dir.relative_to(DEFAULT_SERVERS_PATH / modpack).as_posix()}


def file_notes(modpack: str, root: str, rel: str) -> list:
    """Avisos para mostrar en el editor al abrir un archivo."""
    notes = []
    if root == "config":
        override = root_dir(modpack, "serverconfig") / rel
        if override.is_file() and not is_stub(override):
            notes.append({"kind": "overridden", "path": root_label(modpack, "serverconfig") + "/" + rel})
        if is_client_file(rel):
            notes.append({"kind": "client"})
    if root == "defaultconfigs":
        notes.append({"kind": "defaultconfigs"})
    full = root_dir(modpack, root) / rel
    if root in EXTRA_ROOTS and is_stub(full):
        notes.append({"kind": "stub"})
    return notes


# ── Guardar, con copia y comprobaciones ──────────────────────────────────────

def mtime_token(path: Path) -> str:
    try:
        return str(path.stat().st_mtime_ns)
    except OSError:
        return ""


def _history_dir() -> Path:
    # Copias de lo anterior a cada guardado (una por archivo), fuera de la
    # carpeta del modpack para que no acaben en copias, paquetes ni en el mundo.
    return DEFAULT_SERVERS_PATH / ".global" / "file-history"


def _history_path(modpack: str, area: str, rel: str) -> Path:
    return _history_dir() / modpack / area / rel


def has_backup(modpack: str, area: str, rel: str) -> bool:
    return _history_path(modpack, area, rel).is_file()


def read_text(path: Path) -> str:
    # newline="" para no perder los \r\n de los archivos de Windows al guardar.
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


def save_file(modpack: str, area: str, rel: str, full_path: Path, *, content: str | None = None,
              changes: dict | None = None, expected_mtime: str = "", force: bool = False) -> dict:
    """
    Guarda content (texto entero) o changes (valores del formulario) en full_path.
    SaveConflict si el archivo cambió desde expected_mtime (salvo force),
    SaveInvalid si el resultado no es válido, ChangeError si algún valor no vale.
    """
    old = read_text(full_path)
    if expected_mtime and not force and mtime_token(full_path) != expected_mtime:
        raise SaveConflict()
    new = apply_changes(full_path.name, old, changes or {}) if changes is not None else content
    if new is None:
        new = old
    check = validate_change(full_path.name, old, new)
    if not check["ok"]:
        raise SaveInvalid(check["error"])
    if new != old:
        backup = _history_path(modpack, area, rel)
        backup.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(backup, old)
        atomic_write_text(full_path, new)
    return {"content": new, "mtime": mtime_token(full_path), "checked": check["checked"],
            "has_backup": has_backup(modpack, area, rel)}


def undo_file(modpack: str, area: str, rel: str, full_path: Path) -> dict:
    """Vuelve a la versión de antes del último guardado (y la actual pasa a ser la copia:
    deshacer dos veces es rehacer)."""
    backup = _history_path(modpack, area, rel)
    if not backup.is_file():
        raise FileNotFoundError(rel)
    previous = read_text(backup)
    current = read_text(full_path)
    atomic_write_text(full_path, previous)
    atomic_write_text(backup, current)
    return {"content": previous, "mtime": mtime_token(full_path), "has_backup": True}


def forget_history(modpack: str) -> None:
    """Al borrar un modpack, sus copias de archivos también sobran."""
    import shutil
    shutil.rmtree(_history_dir() / modpack, ignore_errors=True)


def document(full_path: Path, text: str) -> dict:
    return parse_document(full_path.name, text)


# ── Buscar dentro de los archivos ───────────────────────────────────────────

def search_configs(modpack: str, query: str) -> dict:
    query = query.strip()
    needle = query.lower()
    matches, truncated = [], False
    for root in ("config",) + EXTRA_ROOTS:
        directory = root_dir(modpack, root)
        if root == "config":
            files = [rel for group in get_mod_configs(modpack).values() for rel in group]
        else:
            files = _extra_files(modpack, root)
        for rel in files:
            path = directory / rel
            try:
                if path.stat().st_size > SEARCH_MAX_FILE_BYTES:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if needle not in text.lower():
                continue
            found = 0
            for number, line in enumerate(text.splitlines(), 1):
                index = line.lower().find(needle)
                if index == -1:
                    continue
                start = max(0, index - 60)
                snippet = line[start:index + len(needle) + 80].strip()
                matches.append({"root": root, "path": rel, "line": number, "text": snippet})
                found += 1
                if found >= SEARCH_MAX_PER_FILE or len(matches) >= SEARCH_MAX_MATCHES:
                    break
            if len(matches) >= SEARCH_MAX_MATCHES:
                truncated = True
                return {"matches": matches, "truncated": truncated}
    return {"matches": matches, "truncated": truncated}


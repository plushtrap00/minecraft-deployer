"""
routes/accounts/users.py - Gestión de usuarios (solo admin).

Rutas:
- GET    /api/users           → lista todos los usuarios
- POST   /api/users           → crea un usuario normal
- DELETE /api/users/{username}→ elimina un usuario normal
- DELETE /api/users/{username}/two-factor → quita la verificación en dos pasos
  de otra cuenta (por si ha perdido el móvil y los códigos de recuperación)
"""
import re
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from services.accounts import two_factor
from services.accounts.users import list_users, create_user, delete_user, set_password, set_role, validate_password
from routes.accounts.auth import require_admin as _require_admin

_USERNAME_RE = re.compile(r'^[a-zA-Z0-9_-]{1,16}$')

router = APIRouter(prefix="/api/users", tags=["users"])


class CreateUserBody(BaseModel):
    username: str
    password: str
    role: str = "user"


@router.get("")
def get_users(request: Request):
    _require_admin(request)
    return JSONResponse([{**user, "two_factor": two_factor.is_enabled(user["username"])} for user in list_users()])


@router.post("", status_code=201)
def add_user(request: Request, body: CreateUserBody):
    _require_admin(request)
    username = body.username.strip()
    request.state.activity_params = {"name": username}
    if not _USERNAME_RE.match(username):
        raise HTTPException(status_code=400, detail="Nombre de usuario inválido: solo letras, números, _ y - (máx. 16 caracteres)")
    try:
        validate_password(body.password)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    try:
        user = create_user(username, body.password, body.role)
        return JSONResponse(user, status_code=201)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


class ResetPasswordBody(BaseModel):
    password: str


@router.post("/{username}/password")
def reset_user_password(username: str, request: Request, body: ResetPasswordBody):
    """El admin pone una contraseña nueva a otro usuario (sin borrarlo y crearlo de nuevo). Cierra sus sesiones."""
    _require_admin(request)
    if username == request.state.user:
        raise HTTPException(status_code=400, detail="Para tu propia contraseña usa «Cambiar contraseña» en el menú de tu usuario")
    try:
        set_password(username, body.password)
    except KeyError:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return JSONResponse({"success": True})


class RoleBody(BaseModel):
    role: str


@router.post("/{username}/role")
def change_user_role(username: str, request: Request, body: RoleBody):
    """Da a una cuenta acceso completo o la deja limitada (ver services/accounts/permissions.py)."""
    _require_admin(request)
    request.state.activity_action = "users.role_limited" if body.role == "limited" else "users.role_user"
    try:
        set_role(username, body.role)
    except KeyError:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return JSONResponse({"success": True, "role": body.role})


@router.delete("/{username}")
def remove_user(username: str, request: Request):
    _require_admin(request)
    try:
        found = delete_user(username)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not found:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    return JSONResponse({"success": True})


@router.delete("/{username}/two-factor")
def remove_user_two_factor(username: str, request: Request):
    _require_admin(request)
    if username == request.state.user:
        raise HTTPException(status_code=400, detail="Para la tuya usa «Cambiar contraseña» → Verificación en dos pasos")
    if not two_factor.disable(username):
        raise HTTPException(status_code=404, detail="Esa cuenta no tiene la verificación en dos pasos activada")
    return JSONResponse({"success": True})

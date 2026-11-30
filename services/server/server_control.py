"""
services/server/server_control.py - Arrancar, parar y reiniciar el servidor de
Minecraft desde cualquier sitio: los botones del panel (routes/server/server.py),
las tareas programadas y el reinicio automático tras una caída
(services/server/scheduler.py) usan las mismas funciones.

También recibe los sucesos del hilo lector de la consola (services/server/process.py):
servidor listo, jugadores que entran o salen y el final del proceso, para
avisar por Telegram/Discord y volver a arrancar si se ha caído.
"""
import os
import re
import signal
import stat
import subprocess
import tempfile
import threading
import time
from collections import deque
from contextlib import contextmanager

from fastapi import HTTPException

from app_constants import GRACEFUL_STOP_TIMEOUT_SECONDS
from services.server import process as proc_module
from services.server.metrics import mc_metrics, read_proc_ram, _parse_metrics_line
from services.modpacks.modpack import ensure_rcon_enabled, detect_modpack_version, prune_old_logs_and_crashes
from services.modpacks.pending_mods import get_pending_mods
from services.server import eula
from services.players import sessions
from services.app.notify import notify
from services.server.rcon import RconConnection, RconError
from routes.deps import modpack_path

# Una sola operación de arrancar/parar/reiniciar a la vez (botón del panel,
# tarea programada y reinicio tras caída podrían coincidir).
_control_lock = threading.RLock()


class EulaRequiredError(Exception):
    """El servidor no tiene la EULA de Minecraft aceptada: una persona tiene que aceptarla."""


class PendingModsError(Exception):
    def __init__(self, pending: list):
        super().__init__("Faltan mods por instalar")
        self.pending = pending


def is_running() -> bool:
    with proc_module.mc_process_lock:
        proc = proc_module.mc_process
        return proc is not None and proc.poll() is None


def running_modpack() -> str | None:
    return proc_module.mc_running_modpack if is_running() else None


def deployer_line(text: str) -> None:
    """Línea propia del panel en la consola (en amarillo)."""
    proc_module._broadcast("\x1b[33m[Deployer] " + text + "\x1b[0m")


# ── Arrancar ──────────────────────────────────────────────────────────────────
_SOURCE_VARIABLES_RE = re.compile(
    rb'(?m)^([ \t]*(?:source|\.)[ \t]+["\']?(?:\./)?variables\.txt["\']?[ \t]*)(\r?)$'
)


def patch_sourced_variables(script: bytes) -> bytes:
    """
    Los start.sh de ServerPackCreator leen RESTART y WAIT_FOR_USER_INPUT de
    variables.txt («source ./variables.txt») al ejecutarse, así que ni el
    parche de RESTART de arriba ni las variables de entorno del Popen les
    afectan. Justo después de esa línea se fuerzan las dos a false: con
    WAIT_FOR_USER_INPUT=true, al cerrarse Minecraft por su cuenta (caída o
    /stop en el juego) el script se quedaba en «Press any key to continue»
    esperando una tecla que nunca llega, y el panel lo seguía viendo en marcha.
    """
    return _SOURCE_VARIABLES_RE.sub(rb'\1\2\nRESTART=false\2\nWAIT_FOR_USER_INPUT=false\2', script)


_RESTART_ASSIGN_RE = re.compile(rb'(?m)^(\s*RESTART\s*=\s*)["\']?true["\']?')
# «${ATM10_RESTART:-true}», «${RESTART:=true}»...: el bucle propio del script
# se activa si la variable no está definida. El nombre cambia en cada pack
# (ATM9_RESTART, ATM10_RESTART...), así que vale cualquiera que acabe en RESTART.
_RESTART_DEFAULT_RE = re.compile(rb'\$\{(\w*RESTART)(:?[-=])(["\']?)true\3\}', re.IGNORECASE)


def disable_script_restart_loop(script: bytes) -> bytes:
    """
    Muchos scripts de arranque relanzan java en un bucle cuando se cierra
    («Restarting automatically in 10 seconds»). El panel ya tiene su propio
    reinicio tras caída (opcional), y con el bucle del script un «stop» desde la
    consola o desde el juego volvía a encender el servidor. Se desactiva tanto
    la asignación «RESTART=true» como el valor por defecto «${X_RESTART:-true}».
    """
    script = _RESTART_ASSIGN_RE.sub(rb'\1false', script)
    script = _RESTART_DEFAULT_RE.sub(rb'${\1\2\3false\3}', script)
    return patch_sourced_variables(script)


def start_server(modpack: str, force: bool = False, keep_output: bool = False) -> None:
    """
    Arranca el servidor. Lanza HTTPException (400/404) o PendingModsError si
    no se puede. keep_output: no vaciar la consola (al volver a arrancar tras
    una caída, para que se siga viendo qué pasó).
    """
    with _control_lock, proc_module.mc_process_lock:
        if proc_module.mc_process is not None and proc_module.mc_process.poll() is None:
            raise HTTPException(status_code=400, detail="Ya hay un servidor en marcha")

        server_dir = modpack_path(modpack)

        # La EULA la acepta una persona desde el panel (services/server/eula.py),
        # nunca el panel por su cuenta: ni con force se arranca sin ella.
        if not eula.accepted(server_dir):
            raise EulaRequiredError()

        # Modpacks de CurseForge instalados con algún mod bloqueado por el autor
        # para descarga por terceros avisan antes de arrancar, pero se puede
        # arrancar igualmente a propósito con force (el aviso volverá a salir en
        # el siguiente intento normal). get_pending_mods() solo lee
        # mods-pendientes.json, así que es instantáneo.
        pending_mods = [] if force else get_pending_mods(modpack)
        if pending_mods:
            raise PendingModsError(pending_mods)

        script = next(
            (server_dir / s for s in ["startserver.sh", "start.sh", "run.sh"] if (server_dir / s).exists()),
            None
        )
        if script is None:
            raise HTTPException(
                status_code=404,
                detail=f"No se encontró script de arranque (startserver.sh / start.sh / run.sh) en {server_dir}"
            )

        # Sin el bucle de reinicio propio del script (ver disable_script_restart_loop)
        script_content = disable_script_restart_loop(script.read_bytes())
        tmp = tempfile.NamedTemporaryFile(mode='wb', suffix='.sh', dir=str(server_dir), delete=False)
        tmp.write(script_content)
        tmp.close()
        patched_script = tmp.name
        os.chmod(patched_script, stat.S_IRWXU | stat.S_IRGRP | stat.S_IROTH)

        if not keep_output:
            with proc_module.mc_output_lock:
                proc_module.mc_output_lines.clear()

        # Antes de cada sesión se podan los logs rotados y crash reports viejos.
        prune_old_logs_and_crashes(modpack)

        # Si se cambió online-mode desde la instalación, los ops/whitelist/bans
        # tienen los UUID del otro modo y Minecraft no reconocería a nadie.
        try:
            from services.players.players import adapt_player_uuids
            adapted = adapt_player_uuids(modpack)
        except Exception:
            adapted = []
        if adapted:
            deployer_line("Jugadores adaptados al online-mode actual del servidor: " + ", ".join(adapted))

        rcon_info = ensure_rcon_enabled(modpack)
        if rcon_info:
            proc_module.mc_rcon_host = rcon_info["host"]
            proc_module.mc_rcon_port = rcon_info["port"]
            proc_module.mc_rcon_password = rcon_info["password"]
            proc_module.mc_rcon_conn = RconConnection(
                rcon_info["host"], rcon_info["port"], rcon_info["password"]
            )
        else:
            proc_module.mc_rcon_host = None
            proc_module.mc_rcon_port = None
            proc_module.mc_rcon_password = None
            proc_module.mc_rcon_conn = None

        proc_module.mc_modloader = detect_modpack_version(modpack).get("modloader")
        proc_module.mc_stop_requested = False
        proc_module.mc_stopping = False

        proc = subprocess.Popen(
            ["bash", patched_script],
            cwd=str(server_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.PIPE,
            start_new_session=True,
            env={**os.environ, "RESTART": "false", "WAIT_FOR_USER_INPUT": "false"},
        )
        proc_module.mc_process = proc
        proc_module.mc_running_modpack = modpack

        threading.Thread(target=proc_module._reader_thread, args=(proc, patched_script), daemon=True).start()
        threading.Thread(target=proc_module._script_watchdog, args=(proc,), daemon=True).start()

        if proc_module.mc_rcon_conn is not None:
            threading.Thread(
                target=_rcon_warmup, args=(proc_module.mc_rcon_conn, proc), daemon=True
            ).start()


def _rcon_warmup(conn: RconConnection, proc: subprocess.Popen):
    """Autentica el RCON en cuanto el puerto esté disponible."""
    while proc.poll() is None and not proc_module.mc_stopping:
        try:
            conn.command("list")
            return
        except (RconError, OSError):
            time.sleep(5)


# ── Parar ─────────────────────────────────────────────────────────────────────
def stop_server(timeout: float = GRACEFUL_STOP_TIMEOUT_SECONDS) -> bool:
    """
    Para el servidor guardando antes el mundo. Bloquea hasta que termina (hay
    que llamarla desde un hilo). Devuelve True si cerró por las buenas.
    Lanza HTTPException(400) si no hay servidor en marcha.
    """
    with _control_lock:
        with proc_module.mc_process_lock:
            proc = proc_module.mc_process
            if proc is None or proc.poll() is not None:
                raise HTTPException(status_code=400, detail="No hay servidor en marcha")
            proc_module.mc_stop_requested = True
        proc_module.mark_stopping()
        with proc_module.mc_process_lock:
            try:
                proc.stdin.write(b"save-all\n")
                proc.stdin.write(b"stop\n")
                proc.stdin.flush()
            except Exception:
                pass  # si falla escribir a stdin, el kill de grupo de abajo se encarga de todas formas

        # Algunos .sh de arranque tienen su propio bucle que relanza java si no
        # reconocen cómo se les pidió parar: se espera al proceso java real y,
        # en cuanto cierra, se mata todo el grupo antes de que el bucle lo
        # vuelva a lanzar. Si no se encuentra (p. ej. «exec java»), se espera
        # al propio proceso.
        java_pid = proc_module.find_java_descendant_pid(proc.pid)
        if java_pid is not None and java_pid != proc.pid:
            graceful = proc_module.wait_java_exit(java_pid, timeout)
        else:
            graceful = proc_module.wait_process_exit(proc, timeout)

        if proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        # Se espera a que el hilo lector termine de limpiar el estado, para
        # que un arranque justo después (reinicio) no choque con él.
        deadline = time.monotonic() + 15
        while proc_module.mc_process is proc and time.monotonic() < deadline:
            time.sleep(0.2)
        return graceful


def restart_server() -> str:
    """Para y vuelve a arrancar el mismo modpack. Devuelve su nombre."""
    with _control_lock:
        modpack = running_modpack()
        if not modpack:
            raise HTTPException(status_code=400, detail="No hay servidor en marcha")
        stop_server()
        start_server(modpack, force=True)
        return modpack


# ── Comandos ──────────────────────────────────────────────────────────────────
def send_command(cmd: str) -> None:
    with proc_module.mc_process_lock:
        proc = proc_module.mc_process
        if proc is None or proc.poll() is not None:
            raise HTTPException(status_code=400, detail="No hay servidor en marcha")
        try:
            proc.stdin.write((cmd.strip() + "\n").encode("utf-8"))
            proc.stdin.flush()
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))


def say(text: str) -> None:
    """Mensaje a todos los jugadores (no falla si el servidor no está)."""
    try:
        send_command("say " + text)
    except HTTPException:
        pass


@contextmanager
def world_frozen(modpack: str):
    """
    Para copiar el mundo de un servidor encendido sin pillar archivos a medio
    escribir: save-off + save-all flush (esperando a «Saved the game») antes y
    save-on al terminar. Si ese modpack no está encendido, no hace nada.
    """
    frozen = False
    if running_modpack() == modpack and proc_module.mc_ready:
        try:
            waiter = proc_module.expect_line(r"Saved the game|Saved the world|ThreadedAnvilChunkStorage.*all chunks are saved")
            send_command("save-off")
            send_command("save-all flush")
            frozen = True
            if not waiter.wait(120):
                deployer_line("No llegó la confirmación de guardado; se copia igualmente.")
        except HTTPException:
            frozen = False
    try:
        yield
    finally:
        if frozen:
            try:
                send_command("save-on")
            except HTTPException:
                pass


# ── Métricas por RCON ─────────────────────────────────────────────────────────
# El comando propio del modloader responde bien por RCON (a diferencia de
# "spark tps", que devuelve respuesta vacía por RCON: bug conocido en
# https://github.com/lucko/spark/issues/119).
TPS_COMMANDS_BY_LOADER = {
    "NeoForge": ["neoforge tps", "forge tps"],
    "Forge": ["forge tps"],
}


def refresh_via_rcon(conn: RconConnection, modloader: str | None):
    """Ejecuta list + tps del modloader por RCON (no por stdin)."""
    try:
        resp = conn.command("list")
        for line in resp.splitlines():
            _parse_metrics_line(line)

        for cmd in TPS_COMMANDS_BY_LOADER.get(modloader, []):
            resp = conn.command(cmd)
            if resp.strip():
                for line in resp.splitlines():
                    _parse_metrics_line(line)
                break

        mc_metrics["rcon_status"] = "ok"
    except RconError as e:
        mc_metrics["rcon_status"] = f"error: {e}"
    except OSError as e:
        mc_metrics["rcon_status"] = f"sin conexión ({e})"


# Varias pestañas (o personas) en la página Servidor piden métricas cada pocos
# segundos: si se acaban de leer, se reutilizan en vez de repetir los comandos.
METRICS_MIN_INTERVAL = 3.0
_last_metrics_refresh = 0.0
_metrics_refresh_lock = threading.Lock()


def refresh_metrics() -> bool:
    """Refresca TPS/jugadores/RAM del servidor encendido. False si no hay servidor."""
    global _last_metrics_refresh
    with proc_module.mc_process_lock:
        proc = proc_module.mc_process
        if proc is None or proc.poll() is not None:
            return False
        conn = proc_module.mc_rcon_conn
        modloader = proc_module.mc_modloader
        stopping = proc_module.mc_stopping
    with _metrics_refresh_lock:
        if time.monotonic() - _last_metrics_refresh < METRICS_MIN_INTERVAL:
            return True
        if stopping:
            pass  # cerrándose: nada por RCON (ver proc_module.mc_stopping)
        elif conn is not None:
            refresh_via_rcon(conn, modloader)
        else:
            mc_metrics["rcon_status"] = "no configurado (reinicia el servidor desde el panel)"
        read_proc_ram(proc.pid)
        _last_metrics_refresh = time.monotonic()
    return True


# ── Sucesos de la consola ─────────────────────────────────────────────────────
_JOIN_LEAVE_RE = re.compile(r"\]:\s*([A-Za-z0-9_]{1,16}) (joined|left) the game\s*$")
_crash_history: deque = deque()  # (momento, modpack) de las últimas caídas
_RESTART_DELAY_SECONDS = 10


def _pregen(event: str, *args) -> None:
    """La pregeneración (services/server/pregen.py) nunca puede romper el control del servidor."""
    try:
        from services.server import pregen
        getattr(pregen, event)(*args)
    except Exception as e:  # noqa: BLE001
        print(f"[pregen] {event}: {e}")


def on_start(modpack: str) -> None:
    _pregen("on_start", modpack)


def on_ready(modpack: str) -> None:
    notify("ready", f"✅ {modpack} está listo para jugar.")
    _pregen("on_ready", modpack)


def on_line(modpack: str, line: str) -> None:
    _pregen("on_line", modpack, line)
    match = _JOIN_LEAVE_RE.search(line)
    if not match:
        return
    name, action = match.groups()
    if action == "joined":
        sessions.joined(modpack, name)
        notify("join", f"👋 {name} ha entrado en {modpack}.")
    else:
        sessions.left(modpack, name)
        notify("leave", f"🚪 {name} ha salido de {modpack}.")
    _pregen("on_players_changed", modpack)


def on_exit(modpack: str, crashed: bool, eula_missing: bool, was_ready: bool, uptime_seconds: float) -> None:
    """El proceso de Minecraft ha terminado (llamado desde el hilo lector)."""
    if not modpack:
        return
    sessions.server_stopped(modpack)
    _pregen("on_exit", modpack)
    if eula_missing:
        # Minecraft se ha negado a arrancar por la EULA (no debería pasar: se
        # comprueba antes de arrancar). No es una caída ni se reintenta.
        return
    if not crashed:
        notify("stopped", f"⏹️ {modpack} se ha parado.")
        return

    from services.server import automation
    settings = automation.load()["auto_restart"]
    now = time.time()
    window = settings["window_minutes"] * 60
    while _crash_history and (now - _crash_history[0][0] > window or _crash_history[0][1] != modpack):
        _crash_history.popleft()
    _crash_history.append((now, modpack))
    attempt = len(_crash_history)
    when = "mientras arrancaba" if not was_ready else f"tras {int(uptime_seconds // 60)} min encendido"

    if settings["enabled"] and attempt <= settings["max_attempts"]:
        message = (f"El servidor se ha caído {when}. Arrancando de nuevo en {_RESTART_DELAY_SECONDS} s "
                   f"(intento {attempt} de {settings['max_attempts']})…")
        deployer_line(message)
        notify("crash", f"💥 {modpack} se ha caído {when}. Lo vuelvo a arrancar "
                        f"(intento {attempt} de {settings['max_attempts']}).")
        _restart_later(modpack, _RESTART_DELAY_SECONDS, f"Arrancando de nuevo tras la caída (intento {attempt}).")
        from services.app import activity
        activity.record("server.crash_restart", params={"modpack": modpack})
        return

    if settings["enabled"]:
        deployer_line(f"El servidor se ha caído {when}. Ya van {attempt} caídas en "
                      f"{settings['window_minutes']} min: no se vuelve a arrancar solo.")
        notify("crash", f"💥 {modpack} se ha caído {when}. Ya van {attempt} caídas seguidas, "
                        "así que no lo vuelvo a arrancar. Échale un vistazo a los logs.")
    else:
        deployer_line(f"El servidor se ha caído {when}.")
        notify("crash", f"💥 {modpack} se ha caído {when}.")


def _restart_later(modpack: str, delay: float, message: str) -> None:
    def run():
        time.sleep(delay)
        if is_running():
            return
        try:
            deployer_line(message)
            start_server(modpack, force=True, keep_output=True)
        except PendingModsError:
            pass
        except Exception as e:
            detail = getattr(e, "detail", None) or str(e)
            deployer_line(f"No se pudo arrancar de nuevo: {detail}")
            notify("crash", f"❌ No se pudo volver a arrancar {modpack}: {detail}")

    threading.Thread(target=run, daemon=True, name="reinicio-tras-caida").start()

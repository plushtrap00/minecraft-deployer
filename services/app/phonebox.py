"""
services/app/phonebox.py - Estado del servidor en un panel PhoneBox (opcional).

PhoneBox (github.com/ersinkoc/phonebox) convierte un móvil en un panel de
escritorio. Si está configurado, un hilo propio le manda cada pocos segundos,
por su puerto Wi-Fi de webhooks, un único valor «mc» con:

- el estado del servidor (parado, arrancando, en marcha, parando) y su modpack,
- los jugadores conectados, TPS y RAM,
- las últimas líneas de la consola (sin colores ANSI),
- la lista de servidores instalados, para elegir cuál arrancar.

Un widget HTML de PhoneBox lo pinta, y sus botones llaman a
routes/app/phonebox.py a través de un atajo del PC (ver allí).

La conexión a PhoneBox es HTTPS con un certificado autofirmado: en vez de una
autoridad, se comprueba la huella SHA-256 que se configura aquí, y si no
coincide no se manda nada (ni siquiera la clave).

Configuración en el .env (se lee en cada vuelta, sin reiniciar la app):
- PHONEBOX_URL          https://<ip-del-pc>:8766
- PHONEBOX_FINGERPRINT  huella SHA-256 del certificado (Ajustes › Wi-Fi & Tailscale)
- PHONEBOX_TOKEN        clave de webhooks de PhoneBox (Ajustes › Webhooks)
Sin las tres, el hilo no hace nada.
"""
import hashlib
import http.client
import json
import os
import re
import ssl
import threading
import time
import urllib.parse
from pathlib import Path

from dotenv import dotenv_values

from services.app import i18n
from services.app.lifecycle import shutdown_event
from services.app.utils import get_modpacks
from services.server import process as proc_module
from services.server.metrics import mc_metrics

_ENV_PATH = Path(__file__).resolve().parent.parent.parent / ".env"

ENV_KEYS = ["PHONEBOX_URL", "PHONEBOX_FINGERPRINT", "PHONEBOX_TOKEN", "PHONEBOX_ACTION_KEY"]

PUSH_KEY = "mc"
INTERVAL_SECONDS = 2
# Si la app deja de mandar (apagada, sin red), el valor desaparece del panel
# en vez de quedarse mostrando un estado viejo como si fuera el actual.
TTL_SECONDS = 30
# Aunque nada cambie, se vuelve a mandar antes de que caduque.
REFRESH_SECONDS = 15
CONSOLE_LINES = 40
MAX_LINE_CHARS = 300
MAX_SERVERS = 50
_TIMEOUT = 5

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")

_worker = None
_worker_lock = threading.Lock()
_wake = threading.Event()

# Último aviso para el panel (p. ej. «hay que aceptar la EULA»), con su hora.
_message_lock = threading.Lock()
_message: dict | None = None


def load_settings() -> dict:
    """Configuración actual (del .env; si no está, de las variables de entorno)."""
    values = dotenv_values(_ENV_PATH) if _ENV_PATH.exists() else {}

    def get(key):
        value = values.get(key)
        if value is None:
            value = os.environ.get(key, "")
        return (value or "").strip()

    return {
        "url": get("PHONEBOX_URL"),
        "fingerprint": get("PHONEBOX_FINGERPRINT").replace(":", "").lower(),
        "token": get("PHONEBOX_TOKEN"),
        "action_key": get("PHONEBOX_ACTION_KEY"),
    }


def push_target(settings: dict) -> tuple[str, int] | None:
    """(host, puerto) si la configuración para mandar está completa y bien formada."""
    if not settings.get("token") or not _FINGERPRINT_RE.match(settings.get("fingerprint", "")):
        return None
    parsed = urllib.parse.urlparse(settings.get("url", ""))
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    try:
        port = parsed.port or 443
    except ValueError:
        return None
    return parsed.hostname, port


def set_message(text: str, level: str = "warn") -> None:
    """Aviso para el panel (se manda con el siguiente estado y caduca al minuto)."""
    global _message
    text = i18n.translate_message(str(text), i18n.default_lang())
    with _message_lock:
        _message = {"text": text[:300], "level": level, "at": int(time.time())}
    _wake.set()


def _current_message() -> dict | None:
    with _message_lock:
        if _message and time.time() - _message["at"] < 60:
            return dict(_message)
    return None


def clean_line(line: str) -> str:
    return _ANSI_RE.sub("", line).replace("\r", "")[:MAX_LINE_CHARS]


def server_state() -> str:
    with proc_module.mc_process_lock:
        proc = proc_module.mc_process
        running = proc is not None and proc.poll() is None
    if not running:
        return "stopped"
    if proc_module.mc_stopping or proc_module.mc_stop_requested:
        return "stopping"
    return "running" if proc_module.mc_ready else "starting"


def snapshot() -> dict:
    """Lo que se manda a PhoneBox. Sin rutas ni secretos: solo lo que se ve en el panel."""
    state = server_state()
    with proc_module.mc_output_lock:
        lines = list(proc_module.mc_output_lines)[-CONSOLE_LINES:]
    data = {
        "state": state,
        "modpack": proc_module.mc_running_modpack if state != "stopped" else None,
        "players": list(mc_metrics.get("players_online") or []) if state != "stopped" else [],
        "playersMax": mc_metrics.get("players_max"),
        "tps": mc_metrics.get("tps") if state == "running" else None,
        "ramMb": mc_metrics.get("ram_used_mb") if state != "stopped" else None,
        "ramMaxMb": mc_metrics.get("ram_max_mb") if state != "stopped" else None,
        "console": [clean_line(line) for line in lines],
        "servers": get_modpacks()[:MAX_SERVERS],
    }
    message = _current_message()
    if message:
        data["message"] = message
    return data


class FingerprintMismatch(Exception):
    """El certificado de PhoneBox no es el configurado: no se manda nada."""


class Pusher:
    """Una conexión HTTPS reutilizable a PhoneBox, con la huella del certificado comprobada."""

    def __init__(self):
        self._conn = None
        self._target = None

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:  # noqa: BLE001
                pass
        self._conn = None

    def _connect(self, host: str, port: int, fingerprint: str) -> http.client.HTTPSConnection:
        # Autofirmado: no hay autoridad que lo avale, se compara la huella.
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        conn = http.client.HTTPSConnection(host, port, context=context, timeout=_TIMEOUT)
        conn.connect()
        der = conn.sock.getpeercert(binary_form=True)
        if hashlib.sha256(der).hexdigest() != fingerprint:
            conn.close()
            raise FingerprintMismatch("la huella del certificado de PhoneBox no coincide: no se ha mandado nada")
        return conn

    def push(self, settings: dict, data: dict) -> None:
        target = push_target(settings)
        if target is None:
            raise ValueError("PhoneBox no está configurado")
        key = (target, settings["fingerprint"])
        if key != self._target:
            self.close()
            self._target = key
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        for attempt in (1, 2):
            try:
                if self._conn is None:
                    self._conn = self._connect(target[0], target[1], settings["fingerprint"])
                self._conn.request("POST", f"/api/push/{PUSH_KEY}?ttl={TTL_SECONDS}", body=body, headers={
                    "Authorization": f"Bearer {settings['token']}",
                    "Content-Type": "application/json",
                    "User-Agent": "ServerDeployerForMinecraft",
                })
                response = self._conn.getresponse()
                response.read()
                if response.status >= 400:
                    raise PermissionError(f"PhoneBox respondió {response.status}")
                return
            except PermissionError:
                self.close()
                raise
            except (OSError, http.client.HTTPException):
                # Conexión reutilizada que PhoneBox ya cerró: se reintenta una vez con otra.
                self.close()
                if attempt == 2:
                    raise


def _run() -> None:
    pusher = Pusher()
    last_body = None
    last_sent = 0.0
    last_error = None
    while not shutdown_event.is_set():
        settings = load_settings()
        if push_target(settings) is None:
            pusher.close()
            last_body = None
            _wake.wait(30)
            _wake.clear()
            continue
        try:
            data = snapshot()
            body = json.dumps(data, sort_keys=True, ensure_ascii=False)
            if body != last_body or time.time() - last_sent >= REFRESH_SECONDS:
                pusher.push(settings, data)
                last_body, last_sent = body, time.time()
            if last_error is not None:
                print("📱 PhoneBox: conectado de nuevo")
                last_error = None
        except Exception as e:  # noqa: BLE001 - un fallo de red nunca para el hilo
            text = str(e) or type(e).__name__
            if text != last_error:
                print(f"📱 PhoneBox: no se ha podido mandar el estado ({text})")
                last_error = text
            last_body = None
            _wake.wait(10)
            _wake.clear()
            continue
        _wake.wait(INTERVAL_SECONDS)
        _wake.clear()
    pusher.close()


def start() -> None:
    """Arranca el hilo (una vez). Sin configuración se queda dormido sin hacer nada."""
    global _worker
    with _worker_lock:
        if _worker is not None and _worker.is_alive():
            return
        _worker = threading.Thread(target=_run, name="phonebox-push", daemon=True)
        _worker.start()


def wake() -> None:
    """Manda el estado ya (tras arrancar o parar desde el panel)."""
    _wake.set()

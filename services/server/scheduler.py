"""
services/server/scheduler.py - Hilo en segundo plano que, cada pocos segundos:

- toma una muestra de rendimiento por minuto del servidor encendido
  (services/server/history.py), aunque nadie tenga el panel abierto;
- hace las copias automáticas del mundo cada N horas mientras está encendido;
- ejecuta las tareas programadas (services/server/automation.py) a su hora, con
  avisos previos a los jugadores para reinicios y paradas;
- los lunes desde las 10:00 manda por Telegram/Discord el resumen de la
  semana (services/players/sessions.py), una sola vez por semana.

Las horas son las del sistema donde corre el panel (en Docker suele ser UTC
si no se configura TZ): el panel muestra esa hora junto a las tareas.
"""
import json
import threading
import time
from datetime import datetime, timedelta

from fastapi import HTTPException

from services.app import activity, i18n, notify as notify_module

from services.server import automation, history, server_control

from services.worlds import backups

from services.players import sessions
from services.server import process as proc_module
from services.server.metrics import mc_metrics
from services.app.notify import notify

TICK_SECONDS = 15
SAMPLE_SECONDS = 60

_thread = None
_stop = threading.Event()
_done_keys: dict = {}            # (tarea, fecha y hora, fase) ya ejecutados
_task_status: dict = {}          # tarea -> {"at", "ok", "message"} de la última vez
_backup_running = threading.Event()
_last_sample = 0.0
_last_prune = 0.0
_waiting_empty: dict = {}        # tarea -> {"task", "deadline"}: esperando a que no haya nadie
_idle = {"modpack": None, "since": None}  # desde cuándo está vacío el servidor encendido


def task_status() -> dict:
    return dict(_task_status)


def _players_online() -> int:
    return len(mc_metrics.get("players_online") or [])


def describe_task(task: dict) -> str:
    if task["kind"] == "command":
        return f"comando «{task['command']}»"
    if task["kind"] == "start":
        return f"encender {task['modpack']}"
    return automation.TASK_KINDS[task["kind"]].lower()


def _phases(task: dict) -> list:
    """Minutos antes de la hora en que hay que hacer algo: avisos y la acción (0)."""
    warn = task.get("warn_minutes") or 0
    phases = {0}
    if warn:
        phases.add(warn)
        if warn > 1:
            phases.add(1)
    return sorted(phases, reverse=True)


def due_phases(task: dict, now: datetime) -> list:
    """Fases de una tarea que tocan en este minuto: [(minutos_antes, clave)]."""
    due = []
    if not task.get("enabled"):
        return due
    for minutes in _phases(task):
        target = now + timedelta(minutes=minutes)
        if target.strftime("%H:%M") == task["time"] and target.weekday() in task["days"]:
            due.append((minutes, (task["id"], target.strftime("%Y-%m-%d %H:%M"), minutes)))
    return due


def _warn_text(task: dict, minutes: int) -> str:
    action = "se reiniciará" if task["kind"] == "restart" else "se va a parar"
    unit = "minuto" if minutes == 1 else "minutos"
    # Va al chat del juego: en el idioma por defecto del panel.
    return i18n.translate_message(f"El servidor {action} en {minutes} {unit}.", i18n.default_lang())


def run_task(task: dict) -> str:
    """Ejecuta la acción de una tarea. Devuelve un texto con el resultado o lanza."""
    kind = task["kind"]
    if kind == "start":
        if server_control.is_running():
            return "ya había un servidor encendido"
        server_control.start_server(task["modpack"])
        return f"{task['modpack']} arrancando"
    modpack = server_control.running_modpack()
    if not modpack:
        return "no había ningún servidor encendido"
    if kind == "restart":
        server_control.say("Reiniciando el servidor…")
        time.sleep(3)
        server_control.restart_server()
        return f"{modpack} reiniciado"
    if kind == "stop":
        server_control.say("Parando el servidor…")
        time.sleep(3)
        server_control.stop_server()
        return f"{modpack} parado"
    if kind == "command":
        server_control.send_command(task["command"])
        return f"comando enviado a {modpack}"
    if kind == "backup":
        settings = automation.load()["backups"]
        result = backups.create_backup(modpack, "task", keep=settings["keep"], full=settings["full"])
        return f"copia {result['name']}"
    raise ValueError("Tipo de tarea desconocido")


def run_task_in_background(task: dict) -> None:
    def work():
        try:
            message = run_task(task)
            _task_status[task["id"]] = {"at": datetime.now().isoformat(timespec="seconds"), "ok": True, "message": message}
            notify("task", f"⏰ Tarea programada ({describe_task(task)}): {message}.")
            activity.record("automation.task", detail=f"{describe_task(task)}: {message}")
        except server_control.EulaRequiredError:
            _fail(task, "falta aceptar la EULA de Minecraft (se acepta al iniciarlo desde el panel)")
        except server_control.PendingModsError as e:
            _fail(task, "faltan mods por instalar: " + ", ".join(e.pending))
        except HTTPException as e:
            _fail(task, str(e.detail))
        except Exception as e:
            _fail(task, str(e))

    threading.Thread(target=work, daemon=True, name="tarea-" + task["id"]).start()


def _fail(task: dict, message: str) -> None:
    _task_status[task["id"]] = {"at": datetime.now().isoformat(timespec="seconds"), "ok": False, "message": message}
    notify("task", f"⚠️ La tarea programada ({describe_task(task)}) ha fallado: {message}")


def _check_tasks(now: datetime) -> None:
    for task in automation.load()["tasks"]:
        for minutes, key in due_phases(task, now):
            if key in _done_keys:
                continue
            _done_keys[key] = time.time()
            if minutes > 0:
                if server_control.is_running():
                    server_control.say(_warn_text(task, minutes))
            elif task.get("only_empty") and server_control.is_running() and _players_online():
                _waiting_empty[task["id"]] = {"task": task, "deadline": time.time() + task["wait_minutes"] * 60}
                _task_status[task["id"]] = {"at": now.isoformat(timespec="seconds"), "ok": True,
                                            "message": "esperando a que no haya nadie conectado"}
            else:
                run_task_in_background(task)
    # Las claves de hace más de un día ya no pueden repetirse.
    old = time.time() - 86400
    for key in [k for k, at in _done_keys.items() if at < old]:
        _done_keys.pop(key, None)


def _check_waiting_empty() -> None:
    """Tareas «solo si no hay nadie» que encontraron gente: se hacen en cuanto se vacía."""
    for task_id, waiting in list(_waiting_empty.items()):
        task = waiting["task"]
        if not server_control.is_running():
            _waiting_empty.pop(task_id, None)
            _task_status[task_id] = {"at": datetime.now().isoformat(timespec="seconds"), "ok": True,
                                     "message": "el servidor ya se había parado"}
        elif not _players_online():
            _waiting_empty.pop(task_id, None)
            run_task_in_background(task)
        elif time.time() > waiting["deadline"]:
            _waiting_empty.pop(task_id, None)
            _fail(task, f"no se ha hecho: siguió habiendo gente conectada durante {task['wait_minutes']} min")


def _maybe_idle_stop() -> None:
    """Apaga el servidor si lleva idle_stop.minutes sin nadie conectado."""
    settings = automation.load()["idle_stop"]
    modpack = server_control.running_modpack()
    if not settings["enabled"] or not modpack or not proc_module.mc_ready:
        _idle.update(modpack=None, since=None)
        return
    now = time.time()
    if _players_online():
        _idle.update(modpack=modpack, since=None)
        return
    if _idle["since"] is None or _idle["modpack"] != modpack:
        _idle.update(modpack=modpack, since=now)
        return
    if now - _idle["since"] < settings["minutes"] * 60:
        return
    _idle.update(modpack=None, since=None)
    minutes = settings["minutes"]
    server_control.deployer_line(f"Nadie conectado desde hace {minutes} min: apagando el servidor.")
    activity.record("server.idle_stop", params={"modpack": modpack, "minutes": minutes})
    threading.Thread(target=server_control.stop_server, daemon=True, name="apagado-sin-jugadores").start()


WEEKLY_STATE_FILE = sessions.SESSIONS_FILE.parent / "weekly_summary.json"
WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _number(value: float, lang: str) -> str:
    text = f"{value:g}" if isinstance(value, float) else str(value)
    return text.replace(".", ",") if lang == "es" else text


def weekly_message(now: float | None = None, lang: str = "es") -> str:
    """El resumen de los últimos 7 días, ya en el idioma de los avisos."""
    summary = sessions.week_summary(now=now)
    streak = sessions.streak(now=now)
    lines = [("📊 Resumen de la semana", {})]
    if not summary["players"]:
        lines.append(("Esta semana no ha jugado nadie. ¡El servidor os echa de menos!", {}))
    else:
        lines.append(("👥 Jugadores: {players} · Horas jugadas: {hours} · Partidas: {sessions}",
                      {"players": summary["players"], "hours": _number(summary["hours"], lang),
                       "sessions": summary["sessions"]}))
        top = summary["top"][0]
        lines.append(("🏆 Quien más ha jugado: {player} ({hours} h)",
                      {"player": top["player"], "hours": _number(round(top["minutes"] / 60, 1), lang)}))
        if summary["new_players"]:
            lines.append(("🆕 Caras nuevas: {names}", {"names": ", ".join(summary["new_players"])}))
        day = WEEKDAYS[summary["busiest_weekday"]]
        lines.append(("📅 El día con más juego: {day}", {"day": i18n.translate_message(day, lang)}))
    if streak["current"] >= 2:
        lines.append(("🔥 Racha: {n} días seguidos con alguien jugando", {"n": streak["current"]}))
    # Se traduce la plantilla y luego se rellenan los huecos: los nombres de
    # los jugadores son datos y no se traducen (un jugador «Nuevo» sigue siéndolo).
    result = []
    for template, params in lines:
        text = i18n.translate_message(template, lang)
        for key, value in params.items():
            text = text.replace("{" + key + "}", str(value))
        result.append(text)
    return "\n".join(result)


def _maybe_weekly_summary(now: datetime | None = None) -> None:
    now = now or datetime.now()
    if now.weekday() != 0 or now.hour < 10:
        return
    year, week, _ = now.isocalendar()
    key = f"{year}-W{week:02d}"
    try:
        state = json.loads(WEEKLY_STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if state.get("week") == key:
        return
    settings = notify_module.load_settings()
    if "weekly" not in settings["events"] or not notify_module.is_configured(settings):
        return
    WEEKLY_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    WEEKLY_STATE_FILE.write_text(json.dumps({"week": key}), encoding="utf-8")
    lang = settings.get("language") or i18n.default_lang()
    notify("weekly", weekly_message(now.timestamp(), lang))


def _maybe_auto_backup() -> None:
    settings = automation.load()["backups"]
    modpack = server_control.running_modpack()
    if not settings["enabled"] or not modpack or not proc_module.mc_ready or _backup_running.is_set():
        return
    last = backups.last_backup_time(modpack, reasons=("auto",))
    started = proc_module.mc_ready_since or time.time()
    # La primera automática de cada sesión, a las N horas de arrancar (no al
    # momento: si se acaba de encender no hay nada nuevo que guardar).
    reference = max(last or 0, started)
    if time.time() - reference < settings["interval_hours"] * 3600:
        return

    def work():
        _backup_running.set()
        try:
            result = backups.create_backup(modpack, "auto", keep=settings["keep"], full=settings["full"])
            notify("backup_done", f"💾 Copia automática de {modpack} hecha ({result['size'] // 1048576} MB).")
            activity.record("backups.auto", params={"modpack": modpack}, detail=result.get("name"))
        except Exception as e:
            detail = getattr(e, "detail", None) or str(e)
            server_control.deployer_line(f"La copia automática ha fallado: {detail}")
            notify("backup_failed", f"⚠️ La copia automática de {modpack} ha fallado: {detail}")
        finally:
            _backup_running.clear()

    threading.Thread(target=work, daemon=True, name="copia-automatica").start()


def _maybe_sample() -> None:
    global _last_sample, _last_prune
    now = time.time()
    if now - _last_sample < SAMPLE_SECONDS:
        return
    modpack = server_control.running_modpack()
    if not modpack or not proc_module.mc_ready:
        return
    _last_sample = now
    server_control.refresh_metrics()
    history.append(modpack, {
        "t": now,
        "tps": mc_metrics.get("tps"),
        "mspt": mc_metrics.get("mspt"),
        "players": len(mc_metrics.get("players_online") or []),
        "ram": mc_metrics.get("ram_used_mb"),
    })
    if now - _last_prune > 3600:
        _last_prune = now
        history.prune_all()


def _loop() -> None:
    steps = (
        ("tareas", lambda: _check_tasks(datetime.now())),
        ("esperando a que se vacíe", _check_waiting_empty),
        ("apagado sin jugadores", _maybe_idle_stop),
        ("resumen semanal", _maybe_weekly_summary),
        ("copias", _maybe_auto_backup),
        ("historial", _maybe_sample),
    )
    while not _stop.wait(TICK_SECONDS):
        for name, step in steps:
            try:
                step()
            except Exception as e:
                print(f"[planificador] {name}: {e!r}", flush=True)


def start() -> None:
    global _thread
    if _thread is None or not _thread.is_alive():
        _stop.clear()
        _thread = threading.Thread(target=_loop, daemon=True, name="planificador")
        _thread.start()


def stop() -> None:
    _stop.set()

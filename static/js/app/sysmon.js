// ── Monitor de sistema ────────────────────────────────────────────────────────
var sysmonOpen = false;
var sysmonSSE = null;

document.getElementById('btn-logout').addEventListener('click', function() {
  showConfirm(t('¿Cerrar sesión?'), t('Tendrás que volver a entrar con tu usuario y contraseña.'), endSession, {
    icon: '⏻', confirmLabel: t('Cerrar sesión')
  });
});

document.getElementById('btn-sysmon').addEventListener('click', function() {
  sysmonOpen = !sysmonOpen;
  var panel = document.getElementById('sysmon-panel');
  if (sysmonOpen) {
    panel.classList.add('open');
    this.classList.add('active');
    startSysmonStream();
  } else {
    panel.classList.remove('open');
    this.classList.remove('active');
    stopSysmonStream();
  }
});

document.getElementById('sysmon-close-btn').addEventListener('click', function() {
  sysmonOpen = false;
  document.getElementById('sysmon-panel').classList.remove('open');
  document.getElementById('btn-sysmon').classList.remove('active');
  stopSysmonStream();
});

var AUTO_UPDATE_STATUS_POLL_MS = 30000;
var AUTO_UPDATE_RESTART_POLL_MS = 2000;
var AUTO_UPDATE_RESTART_MAX_WAIT_MS = 120000; // ~2 minutos de margen antes de rendirse
var lastSysmonStats = null;
var lastAutoUpdateStatus = null;
var autoUpdateChecking = false;
var autoUpdateRestarting = false;
var autoUpdateRestartStartedAt = null;
var autoUpdatePollTimer = null;

// resume: se reabre al volver a la pestaña; se deja lo último pintado en
// vez del esqueleto de carga.
function startSysmonStream(resume) {
  if (sysmonSSE) {
    return;
  }
  if (!resume || !lastSysmonStats) {
    document.getElementById('sysmon-body').innerHTML = loadingHtml();
  }
  sysmonSSE = new EventSource('/api/system-stats/stream');
  sysmonSSE.onmessage = function(event) {
    var data;
    try {
      data = JSON.parse(event.data);
    } catch (e) {
      return;
    }
    if (data.error || !data.cpu) {
      document.getElementById('sysmon-body').innerHTML =
        '<p class="text-red text-sm">' + escHtml(t('Error: {error}', { error: data.error || t('Respuesta inesperada del servidor') })) + '</p>';
      return;
    }
    lastSysmonStats = data;
    renderSysmon(data);
  };
}

function stopSysmonStream() {
  if (sysmonSSE) {
    sysmonSSE.close();
    sysmonSSE = null;
  }
}

// Con la pestaña del navegador oculta no hace falta el stream de CPU/RAM.
document.addEventListener('visibilitychange', function() {
  if (document.hidden) {
    stopSysmonStream();
  } else if (sysmonOpen) {
    startSysmonStream(true);
  }
});

// El estado de auto-actualización se pide aparte del stream de CPU/RAM/temp, y
// corre SIEMPRE desde que carga la página (no solo mientras el panel está
// abierto): así el badge de notificación en la pestaña "Sistema" se puede
// encender aunque el usuario nunca haya abierto el panel.
//
// Un único bucle (con setTimeout encadenado, no dos intervalos separados) se
// autoprograma con un intervalo lento en operación normal y uno rápido
// mientras se está esperando que la app vuelva a responder tras un
// "Actualizar ahora" — antes había un segundo poll dedicado y más rápido para
// ese caso, corriendo en paralelo con este, y bajo cualquier retraso del
// navegador (por ejemplo, si la pestaña queda en segundo plano y Chrome
// empieza a limitar los timers) ese poll paralelo podía directamente no
// completar sus intentos a tiempo, dejando la recarga automática sin
// dispararse nunca aunque la app ya hubiera vuelto a responder hacía rato.
function scheduleNextAutoUpdatePoll() {
  var delay = autoUpdateRestarting ? AUTO_UPDATE_RESTART_POLL_MS : AUTO_UPDATE_STATUS_POLL_MS;
  autoUpdatePollTimer = setTimeout(loadAutoUpdateStatus, delay);
}

function loadAutoUpdateStatus() {
  var wasRestarting = autoUpdateRestarting;
  // Sin sesión no hay nada que preguntar (daría 401): el bucle sigue y
  // onLoginSuccess() lo adelanta en cuanto se entra.
  if (!wasRestarting && !document.getElementById('login-screen').classList.contains('hidden')) {
    scheduleNextAutoUpdatePoll();
    return;
  }
  apiFetch('/api/auto-update/status')
    .then(function(response) { return response.json(); })
    .then(function(data) {
      lastAutoUpdateStatus = data;
      if (wasRestarting) {
        // La app volvió a responder tras el reinicio: se recarga la página
        // entera para que quede visualmente claro que ya terminó, en vez de
        // solo refrescar el panel.
        autoUpdateRestarting = false;
        hideRestartOverlay();
        showToast(t('Actualizado. Recargando la página…'), 'success');
        setTimeout(function() { window.location.reload(); }, 800);
        return;
      }
      // Un fallo al pintar el panel no puede caer en el .catch de abajo: ahí
      // se interpreta como que la app dejó de responder y se muestra el
      // aviso de reinicio (y luego se recarga la página) sin motivo.
      try {
        updateSysmonBadge();
        if (lastSysmonStats) {
          renderSysmon(lastSysmonStats);
        }
      } catch (renderError) {
        console.error('No se pudo pintar el panel de Sistema', renderError);
      }
      scheduleNextAutoUpdatePoll();
    })
    .catch(function(error) {
      if (error && error.message === 'Sesión expirada') {
        // apiFetch ya llamó a logout() — pasa de forma normal la primera vez
        // que carga la página sin sesión todavía (esta llamada sale disparada
        // en cuanto se define, sin esperar al login). Aun así hay que seguir
        // programando el siguiente intento: si no, en cuanto el usuario inicia
        // sesión de verdad (sin recargar la página) este bucle queda muerto
        // para siempre y el aviso de actualización nunca se vuelve a comprobar.
        scheduleNextAutoUpdatePoll();
        return;
      }
      if (!wasRestarting) {
        // Esta pestaña no pidió ningún reinicio, pero de golpe la app dejó de
        // responder -- probablemente otra sesión disparó uno (auto-actualización
        // o el panel de Configuración). Se trata igual que uno propio: bloquear
        // la interacción hasta que vuelva a responder, en vez de dejar que el
        // usuario siga tocando botones contra un servidor que se está reiniciando.
        beginRestartWatch();
        return;
      }
      if (autoUpdateRestartStartedAt !== null
          && Date.now() - autoUpdateRestartStartedAt > AUTO_UPDATE_RESTART_MAX_WAIT_MS) {
        autoUpdateRestarting = false;
        hideRestartOverlay();
        showToast(t('La app está tardando en volver a responder. Recarga la página a mano en unos segundos.'), 'error');
        if (lastSysmonStats) {
          renderSysmon(lastSysmonStats);
        }
      }
      scheduleNextAutoUpdatePoll();
    });
}

loadAutoUpdateStatus();

function updateSysmonBadge() {
  var badge = document.getElementById('sysmon-nav-badge');
  if (!badge) {
    return;
  }
  var status = lastAutoUpdateStatus;
  var hasUpdate = !autoUpdateRestarting && !!(status && ((status.enabled && status.commits_behind > 0) || status.restart_pending));
  badge.style.display = hasUpdate ? '' : 'none';
  // En móvil "Sistema" vive dentro del menú "Más": el aviso se repite en
  // ese botón para que no quede escondido.
  var moreBadge = document.getElementById('nav-more-badge');
  if (moreBadge) {
    moreBadge.style.display = hasUpdate ? '' : 'none';
  }
}

// El botón "Actualizar ahora" se recrea en cada render de renderAutoUpdateSection()
// (sysmon-body se reescribe entero), así que el listener se delega en el
// contenedor estable en vez de reengancharse a mano cada vez.
document.getElementById('sysmon-body').addEventListener('click', function(event) {
  if (event.target.closest('#auto-update-apply-btn')) {
    applyAutoUpdate();
  }
  if (event.target.closest('#auto-update-check-btn')) {
    checkForUpdatesNow();
  }
  if (event.target.closest('#sysmon-restart-btn')) {
    doAppRestart(document.getElementById('sysmon-restart-btn'));
  }
});

// Botón "Comprobar ahora" — antes vivía arriba junto a CPU/RAM (donde solo
// forzaba un refresco de un stream que ya se actualiza solo), reaprovechado
// aquí para forzar una comprobación real contra GitHub sin esperar al próximo
// ciclo del bucle en segundo plano.
function checkForUpdatesNow() {
  autoUpdateChecking = true;
  if (lastSysmonStats) {
    renderSysmon(lastSysmonStats);
  }
  apiFetch('/api/auto-update/check', { method: 'POST' })
    .then(function(response) {
      return response.json().then(function(data) { return { ok: response.ok, data: data }; });
    })
    .then(function(result) {
      autoUpdateChecking = false;
      if (result.ok) {
        lastAutoUpdateStatus = result.data;
        updateSysmonBadge();
        showToast(
          result.data.commits_behind > 0
            ? t('Hay {n} commit(s) nuevos disponibles', { n: result.data.commits_behind })
            : t('Ya tienes la última versión'),
          'success'
        );
      } else {
        showToast(result.data.detail || t('No se pudo comprobar'), 'error');
      }
      if (lastSysmonStats) {
        renderSysmon(lastSysmonStats);
      }
    })
    .catch(function() {
      autoUpdateChecking = false;
      showToast(t('Error de red al comprobar actualizaciones'), 'error');
      if (lastSysmonStats) {
        renderSysmon(lastSysmonStats);
      }
    });
}

function applyAutoUpdate() {
  var btn = document.getElementById('auto-update-apply-btn');
  if (btn) {
    btn.disabled = true;
    btn.textContent = t('Actualizando…');
  }
  apiFetch('/api/auto-update/apply', { method: 'POST' })
    .then(function(response) {
      return response.json().then(function(data) { return { ok: response.ok, data: data }; });
    })
    .then(function(result) {
      if (result.ok) {
        showToast(t('Actualización aplicada. Reiniciando la app…'), 'success');
        beginRestartWatch(t('Aplicando la actualización…'), t('Esto puede tardar unos segundos. No cierres esta pestaña.'));
      } else {
        showToast(result.data.detail || t('No se pudo actualizar'), 'error');
        if (btn) {
          btn.disabled = false;
          btn.textContent = t('Actualizar ahora');
        }
      }
    })
    .catch(function() {
      // La conexión cortándose aquí es justo la señal esperada de que la app
      // ya está reiniciando -- no se trata como un error real.
      showToast(t('Actualización enviada. Reiniciando la app…'), 'success');
      beginRestartWatch(t('Aplicando la actualización…'), t('Esto puede tardar unos segundos. No cierres esta pestaña.'));
    });
}

function beginRestartWatch(title, sub) {
  autoUpdateRestarting = true;
  autoUpdateRestartStartedAt = Date.now();
  showRestartOverlay(title, sub);
  updateSysmonBadge();
  if (lastSysmonStats) {
    renderSysmon(lastSysmonStats);
  }
  if (autoUpdatePollTimer !== null) {
    clearTimeout(autoUpdatePollTimer);
  }
  // Pequeño margen inicial: la app todavía está terminando de mandar esta
  // misma respuesta y programando su propio reinicio (ver schedule_restart
  // en services/app/auto_update.py) antes de que el proceso realmente muera.
  autoUpdatePollTimer = setTimeout(loadAutoUpdateStatus, AUTO_UPDATE_RESTART_POLL_MS);
}

function sysColor(pct) {
  if (pct < 60) {
    return 'ok';
  }
  if (pct < 85) {
    return 'warn';
  }
  return 'bad';
}

function sysBar(label, pct, valLabel) {
  var cls = sysColor(pct);
  return '<div class="sysmon-bar-row">'
    + '<span class="sysmon-bar-label" title="' + escHtml(label) + '">' + escHtml(label) + '</span>'
    + '<div class="sysmon-bar-wrap"><div class="sysmon-bar-fill ' + cls + '" style="--fill:' + (Math.max(0, Math.min(pct, 100)) / 100) + '"></div></div>'
    + '<span class="sysmon-bar-val">' + escHtml(valLabel) + '</span>'
    + '</div>';
}

function renderSysmon(stats) {
  var now = new Date();
  document.getElementById('sysmon-updated').textContent =
    now.getHours().toString().padStart(2, '0') + ':'
    + now.getMinutes().toString().padStart(2, '0') + ':'
    + now.getSeconds().toString().padStart(2, '0');

  var html = '';

  html += '<div class="sysmon-section">';
  html += '<div class="sysmon-section-title">CPU</div>';
  html += sysBar('CPU', stats.cpu.total_percent, fmtNum(stats.cpu.total_percent, 0) + '%');
  html += '</div>';

  html += '<div class="sysmon-section">';
  html += '<div class="sysmon-section-title">RAM</div>';
  html += sysBar('RAM', stats.ram.percent, fmtNum(stats.ram.used_gb, 1) + ' / ' + fmtNum(stats.ram.total_gb, 1) + ' GB');
  html += '</div>';

  html += '<div class="sysmon-section">';
  html += '<div class="sysmon-section-title">' + t('Temperatura') + '</div>';
  if (stats.cpu_temp === null && stats.gpu_temp === null) {
    html += '<span class="sysmon-no-temps">' + t('Sin sensores detectados. Instala: {command}', { command: '<code>sudo apt install lm-sensors && sudo sensors-detect --auto</code>' }) + '</span>';
  } else {
    if (stats.cpu_temp !== null) {
      html += sysBar('CPU', stats.cpu_temp, fmtNum(stats.cpu_temp, 1) + ' °C');
    }
    if (stats.gpu_temp !== null) {
      html += sysBar('GPU', stats.gpu_temp, fmtNum(stats.gpu_temp, 1) + ' °C');
    }
  }
  html += '</div>';

  html += renderAutoUpdateSection();
  html += renderRestartPendingSection();

  // El cuerpo se reescribe con cada lectura (cada pocos segundos): la lista
  // de novedades conserva su scroll para poder leerla entera.
  var body = document.getElementById('sysmon-body');
  var oldList = body.querySelector('.update-changes-list');
  var listScroll = oldList ? oldList.scrollTop : 0;
  body.innerHTML = html;
  var newList = body.querySelector('.update-changes-list');
  if (newList && listScroll) {
    newList.scrollTop = listScroll;
  }
}

// Aparece solo cuando queda un cambio de .env o de constantes guardado pero
// sin aplicar (ver "Más tarde" en el diálogo que ofrece config_admin.js justo
// tras guardar, y restart_pending en services/app/auto_update.py) — mismo patrón
// de "bloqueado por X" que la sección de auto-actualización de arriba, para
// que el motivo sea igual de visible en los dos casos.
function renderRestartPendingSection() {
  var status = lastAutoUpdateStatus;
  if (!status || !status.restart_pending || autoUpdateRestarting || currentRole !== 'admin') {
    return '';
  }
  var blockedReason = status.server_running
    ? t('hay un servidor de Minecraft en marcha')
    : (status.busy ? status.busy_reasons.join(', ') : null);

  var html = '<div class="sysmon-section">';
  html += '<div class="sysmon-section-title">' + t('Reinicio pendiente') + '</div>';
  html += '<span class="sysmon-no-temps">' + t('Guardaste cambios de .env o de constantes que todavía no se aplicaron.') + '</span>';
  html += '<div class="stack-start">';
  html += '<button type="button" class="btn-secondary btn-sm" id="sysmon-restart-btn"'
    + (blockedReason ? ' disabled' : '') + '>' + t('Reiniciar ahora') + '</button>';
  if (blockedReason) {
    html += '<span class="sysmon-no-temps">' + escHtml(t('Bloqueado: {reason}', { reason: blockedReason })) + '</span>';
  }
  html += '</div></div>';
  return html;
}

// tone: 'green', 'yellow' o 'red' para resaltar el valor (ver .text-* en utilities.css).
function autoUpdateRow(label, value, tone) {
  var valueClass = tone ? ' class="fw-semibold text-' + tone + '"' : '';
  return '<div class="sysmon-proc-row">'
    + '<span class="sysmon-proc-name">' + escHtml(label) + '</span>'
    + '<span class="sysmon-proc-stats"><span' + valueClass + '>' + escHtml(value) + '</span></span>'
    + '</div>';
}

// Qué trae la actualización pendiente: las entradas del historial de
// version.py más nuevas que la instalada (ya en castellano, para el usuario) y
// los commits sin entrada, por su asunto. Ver pending_changes() en
// services/app/auto_update.py.
function updateChangesHtml(status) {
  var changes = status.changes || [];
  var others = status.other_commits || [];
  if (!changes.length && !others.length) {
    return '';
  }
  var html = '<div class="update-changes">'
    + '<div class="update-changes-title">'
    + escHtml(status.remote_version ? t('Qué trae la {version}', { version: status.remote_version }) : t('Qué trae')) + '</div>'
    + '<ul class="update-changes-list">';
  changes.forEach(function(change) {
    var text = change.text.charAt(0).toUpperCase() + change.text.slice(1);
    html += '<li><span class="update-change-version">' + escHtml(change.version) + '</span>'
      + '<span class="update-change-text">' + escHtml(text) + '</span></li>';
  });
  if (others.length) {
    html += '<li><span class="update-change-version">' + (changes.length ? t('Además') : t('Commits')) + '</span>'
      + '<span class="update-change-text">' + others.map(escHtml).join('<br>') + '</span></li>';
  }
  html += '</ul></div>';
  return html;
}

function renderAutoUpdateSection() {
  var status = lastAutoUpdateStatus;
  var html = '<div class="sysmon-section">';
  html += '<div class="sysmon-section-title">' + t('Actualizaciones de la app') + '</div>';

  if (autoUpdateRestarting) {
    html += '<span class="sysmon-no-temps">' + t('Actualización aplicada, esperando a que la app vuelva a responder…') + '</span></div>';
    return html;
  }

  if (!status) {
    html += '<span class="sysmon-no-temps">' + t('Cargando…') + '</span></div>';
    return html;
  }

  html += autoUpdateRow(t('Versión'), appVersion());

  if (!status.enabled) {
    html += '<span class="sysmon-no-temps">' + t('Comprobación automática deshabilitada (AUTO_UPDATE_ENABLED=false en el .env) — puedes comprobar a mano igualmente.') + '</span>';
  } else {
    html += autoUpdateRow(t('Entorno'), status.in_docker ? 'Docker' : t('Nativo (systemd)'));
  }

  if (status.commits_behind > 0) {
    html += autoUpdateRow(t('Estado'), t('{n} commit(s) nuevos disponibles', { n: status.commits_behind }), 'yellow');
    html += updateChangesHtml(status);

    var blockedReason = status.server_running
      ? t('hay un servidor de Minecraft en marcha')
      : (status.busy ? status.busy_reasons.join(', ') : null);

    if (currentRole !== 'admin') {
      html += '<span class="sysmon-no-temps">' + t('Un administrador puede aplicarla desde aquí.') + '</span>';
    } else {
      html += '<div class="stack-start">';
      html += '<button type="button" class="btn-secondary btn-sm" id="auto-update-apply-btn"'
        + (blockedReason ? ' disabled' : '') + '>' + t('Actualizar ahora') + '</button>';
      if (blockedReason) {
        html += '<span class="sysmon-no-temps">' + escHtml(t('Bloqueado: {reason}', { reason: blockedReason })) + '</span>';
      }
      html += '</div>';
    }
  } else if (status.last_check) {
    // Solo "al día" si ya se comprobó de verdad alguna vez (automático o a
    // mano) — si nunca se comprobó, commits_behind sigue en su valor inicial
    // 0 y mostrar "al día" sería un falso positivo.
    html += autoUpdateRow(t('Estado'), t('Al día'), 'green');
  }

  if (status.last_check) {
    var d = new Date(status.last_check * 1000);
    var timeStr = d.getHours().toString().padStart(2, '0') + ':'
      + d.getMinutes().toString().padStart(2, '0') + ':'
      + d.getSeconds().toString().padStart(2, '0');
    html += autoUpdateRow(t('Última comprobación'), timeStr);
  }

  if (status.last_error) {
    html += autoUpdateRow(t('Error'), status.last_error, 'red');
  }

  // Resultado de la última actualización aplicada (ver update_guard.py).
  var last = status.last_update;
  if (last && last.status === 'rolled_back') {
    html += noticeHtml('error', escHtml(t('La actualización a la {to} falló y se ha vuelto a la {from}: {error}.', {
      to: last.to_version || '?', from: last.from_version || '?', error: last.error || '?'
    })));
  } else if (last && last.status === 'verifying') {
    html += autoUpdateRow(t('Última actualización'), t('comprobando que la {version} arranca bien…', { version: last.to_version || '?' }), 'yellow');
  }

  html += '<div class="mt-s">'
    + '<button type="button" class="btn-secondary btn-xs" id="auto-update-check-btn"' + (autoUpdateChecking ? ' disabled' : '') + '>'
    + (autoUpdateChecking ? t('Comprobando…') : t('Comprobar ahora')) + '</button>'
    + '</div>';

  html += '</div>';
  return html;
}

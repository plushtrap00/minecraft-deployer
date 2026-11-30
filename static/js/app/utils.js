// -- Utility helpers ----------------------------------------------------------
function escHtml(str) {
  if (str === null || str === undefined) {
    return '';
  }
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

// Solo enlaces http(s): los page_url vienen de Modrinth/CurseForge y un
// "javascript:" en un href se ejecutaría al hacer clic.
function isWebUrl(url) {
  return typeof url === 'string' && /^https?:\/\//i.test(url);
}

function escRegex(str) {
  return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

// Icono del sprite SVG de index.html (Lucide). Devuelve HTML para meterlo en
// cadenas de innerHTML; hereda el color y el tamaño del texto que lo rodea.
// Rellena una barra de progreso (.bar-fill, .progress-fill, .metric-bar-fill,
// .xp-fill...) al porcentaje dado, de 0 a 100. scene.css la dibuja a todo lo
// ancho y la encoge con scaleX(--fill), que se anima sin recalcular layout.
function setFill(el, percent) {
  var pct = Math.max(0, Math.min(100, Number(percent) || 0));
  el.style.setProperty('--fill', String(pct / 100));
}

// -- Campos secretos (solo escritura) -----------------------------------------
// El servidor nunca manda los secretos guardados (JWT_SECRET, API key de
// CurseForge, token de Telegram, webhook de Discord): solo si están puestos.
// El campo queda vacío; dejarlo así al guardar conserva el que hay, y el
// botón [data-clear-secret] marca que se quite.
var SECRET_SET_PLACEHOLDER = t('Guardado (escribe otro para cambiarlo)');

function setSecretField(inputId, isSet) {
  var input = document.getElementById(inputId);
  if (input.dataset.emptyPlaceholder === undefined) {
    input.dataset.emptyPlaceholder = input.placeholder || '';
  }
  input.value = '';
  delete input.dataset.clear;
  input.dataset.secretSet = isSet ? '1' : '';
  input.placeholder = isSet ? SECRET_SET_PLACEHOLDER : input.dataset.emptyPlaceholder;
  var button = document.querySelector('[data-clear-secret="' + inputId + '"]');
  if (button) {
    button.hidden = !isSet;
    button.textContent = t('Quitar');
  }
}

// Los campos (data-field del botón) marcados para quitar dentro de un
// contenedor: van en el "clear" de la petición de guardar.
function secretsToClear(container) {
  return Array.prototype.filter.call(
    container.querySelectorAll('[data-clear-secret]'),
    function(button) { return document.getElementById(button.dataset.clearSecret).dataset.clear === '1'; }
  ).map(function(button) { return button.dataset.field; });
}

document.addEventListener('click', function(event) {
  var button = event.target.closest && event.target.closest('[data-clear-secret]');
  if (!button) {
    return;
  }
  var input = document.getElementById(button.dataset.clearSecret);
  if (input.dataset.clear !== '1') {
    input.dataset.clear = '1';
    input.value = '';
    input.placeholder = t('Se quitará al guardar');
    button.textContent = t('No quitar');
  } else {
    delete input.dataset.clear;
    input.placeholder = SECRET_SET_PLACEHOLDER;
    button.textContent = t('Quitar');
  }
});

function icon(name) {
  return '<svg class="icon" aria-hidden="true"><use href="#i-' + name + '"/></svg>';
}

// Bloque de carga con la forma aproximada de una lista (ver .skeleton-rows en
// base.css), en lugar de un "Cargando…" suelto.
function loadingHtml() {
  return '<div class="skeleton-rows" role="status" aria-label="' + t('Cargando') + '"><div></div><div></div><div></div></div>';
}

// Botón ocupado mientras dura su petición: spinner en lugar del icono (o
// delante del texto), aria-busy y sin admitir un segundo clic. No se usa
// `disabled` para que conserve su color (el gris de desactivado lo hacía
// saltar). `run` devuelve la promesa de la petición; si el botón ya está
// ocupado no se llama. Con button null solo ejecuta `run`.
function busyWhile(button, run) {
  if (button && button.classList.contains('is-busy')) {
    return Promise.resolve();
  }
  setBusy(button, true);
  return Promise.resolve()
    .then(run)
    .finally(function() { setBusy(button, false); });
}

// Campo que falta o no vale: tiembla, se marca en rojo y recibe el foco, con
// el motivo en un aviso. La marca se quita en cuanto se escribe o se elige
// algo. Sustituye al diálogo modal, que tapaba justo el campo a rellenar.
function flagField(field, message) {
  showToast(message, 'error');
  if (!field) {
    return;
  }
  field.classList.remove('is-invalid');
  void field.offsetWidth;  // reinicia la animación si ya estaba marcado
  field.classList.add('is-invalid');
  field.setAttribute('aria-invalid', 'true');
  if (typeof field.focus === 'function') {
    field.focus();
  }
  var clear = function() {
    field.classList.remove('is-invalid');
    field.removeAttribute('aria-invalid');
    field.removeEventListener('input', clear);
    field.removeEventListener('change', clear);
  };
  field.addEventListener('input', clear);
  field.addEventListener('change', clear);
}

// Lo recién añadido destella una vez al volver a pintar su lista, para ver
// dónde ha caído. markFresh() antes de pedirlo; freshClass() al pintar cada
// fila. Caduca a los 10 s por si la petición falla y no llega a aparecer.
var freshItems = {};

function markFresh(kind, key) {
  freshItems[kind] = { key: String(key).toLowerCase(), until: Date.now() + 10000 };
}

function freshClass(kind, key) {
  var item = freshItems[kind];
  if (!item || Date.now() > item.until || item.key !== String(key).toLowerCase()) {
    return '';
  }
  delete freshItems[kind];
  return ' is-fresh';
}

// Confirmación en el propio botón tras guardar: check y «Guardado» durante un
// momento. Si el botón sigue ocupado (busyWhile), se aplica al terminar.
function flashDone(button, label) {
  if (!button) {
    return;
  }
  if (button.classList.contains('is-busy')) {
    button._pendingDone = label || 'Guardado';
    return;
  }
  if (button.classList.contains('is-done')) {
    clearTimeout(button._doneTimer);
  } else {
    button._doneIdleHtml = button.innerHTML;
  }
  button.innerHTML = icon('check') + escHtml(label || 'Guardado');
  button.classList.add('is-done');
  button._doneTimer = setTimeout(function() {
    button.innerHTML = button._doneIdleHtml;
    button.classList.remove('is-done');
  }, 1600);
}

function setBusy(button, busy) {
  if (!button) {
    return;
  }
  if (busy) {
    button._idleHtml = button.innerHTML;
    var labelled = button.textContent.trim() !== '';
    var spinner = '<span class="btn-spinner' + (labelled ? ' has-label' : '') + '" aria-hidden="true"></span>';
    var firstIcon = button.querySelector(':scope > svg.icon:first-child');
    if (firstIcon) {
      firstIcon.outerHTML = spinner;
    } else {
      button.insertAdjacentHTML('afterbegin', spinner);
    }
    button.classList.add('is-busy');
    button.setAttribute('aria-busy', 'true');
    button.setAttribute('aria-disabled', 'true');
    return;
  }
  if (button._idleHtml !== undefined) {
    button.innerHTML = button._idleHtml;
    delete button._idleHtml;
  }
  button.classList.remove('is-busy');
  button.removeAttribute('aria-busy');
  button.removeAttribute('aria-disabled');
  if (button._pendingDone) {
    var label = button._pendingDone;
    delete button._pendingDone;
    flashDone(button, label);
  }
}

// apiFetch + JSON en una sola promesa que nunca falla: { ok, status, data }.
// Si no hay conexión, ok es false y data.detail explica el problema.
function apiJson(url, opts) {
  return apiFetch(url, opts)
    .then(function(response) {
      return response.json()
        .catch(function() { return {}; })
        .then(function(data) { return { ok: response.ok, status: response.status, data: data || {} }; });
    })
    .catch(function() {
      return { ok: false, status: 0, data: { detail: t('No se pudo conectar con el panel. Comprueba la conexión y vuelve a intentarlo.') } };
    });
}

// Tamaño legible: 1,4 GB, 230 MB, 12 KB.
function formatBytes(bytes) {
  var units = ['B', 'KB', 'MB', 'GB', 'TB'];
  var value = bytes || 0;
  var unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  var digits = unit >= 2 && value < 10 ? 1 : 0;
  return value.toLocaleString(APP_LOCALE, { maximumFractionDigits: digits }) + ' ' + units[unit];
}

// "hace 3 días", "ayer", "hace 2 h"... para fechas en segundos epoch.
function formatRelativeDate(epochSeconds) {
  var sec = Math.max(0, Math.floor(Date.now() / 1000 - epochSeconds));
  if (sec < 3600) {
    return sec < 120 ? t('ahora mismo') : t('hace {n} min', { n: Math.floor(sec / 60) });
  }
  if (sec < 86400) {
    return t('hace {n} h', { n: Math.floor(sec / 3600) });
  }
  var days = Math.floor(sec / 86400);
  if (days === 1) {
    return t('ayer');
  }
  if (days < 30) {
    return t('hace {n} días', { n: days });
  }
  return new Date(epochSeconds * 1000).toLocaleDateString(APP_LOCALE, { day: 'numeric', month: 'short', year: 'numeric' });
}

// Los diálogos y modales reciben su icono como emoji desde muchos sitios
// (showConfirm(..., { icon: '⏳' }), openModListModal(title, '✅', ...)): aquí
// se traducen al icono SVG equivalente para que todo use el mismo juego. Un
// emoji sin equivalente se muestra tal cual. También aceptan directamente el
// nombre de un icono del sprite ('circle-check').
var EMOJI_ICONS = {
  '📦': 'package', '⚠️': 'triangle-alert', '⚠': 'triangle-alert', '✅': 'circle-check',
  '❌': 'circle-x', '🔧': 'wrench', '🖥️': 'monitor', '📥': 'download', '⬇️': 'download',
  '🔗': 'link', '🗑': 'trash-2', '🗑️': 'trash-2', '⏳': 'clock', '🔄': 'refresh-cw',
  'ℹ️': 'info', '⏹': 'square', '⏻': 'log-out', '🧩': 'puzzle', '🔎': 'search', '🔍': 'search'
};

function emojiIcon(emoji) {
  var name = EMOJI_ICONS[emoji] || (/^[a-z0-9-]+$/.test(emoji || '') ? emoji : null);
  return name ? icon(name) : escHtml(emoji || '');
}

// Aviso en línea con su icono: kind es 'ok', 'warn', 'error' o 'info' (ver
// .notice en base.css). html ya tiene que venir escapado.
var NOTICE_ICONS = { ok: 'circle-check', warn: 'triangle-alert', error: 'circle-x', info: 'info' };

function noticeHtml(kind, html) {
  return '<div class="notice notice-' + kind + '">' + icon(NOTICE_ICONS[kind]) + '<div>' + html + '</div></div>';
}

// Etiqueta de modloader con su color propio (ver .loader-tag en server.css).
// Vanilla o desconocido salen en gris; la versión de MC no lleva etiqueta.
function loaderTag(modloader) {
  if (!modloader) {
    return '<span class="loader-tag">Vanilla</span>';
  }
  return '<span class="loader-tag" data-loader="' + escHtml(modloader.toLowerCase()) + '">'
    + escHtml(modloader) + '</span>';
}


// -- Tab en editores de código: inserta indentación en vez de mover el foco ----
// Reutilizable en cualquier textarea de edición de código/config (config-editor,
// props-raw-editor, y cualquier otro que se añada) sin repetir la lógica.
function enableCodeEditorTab(textarea) {
  textarea.addEventListener('keydown', function(event) {
    if (event.key !== 'Tab') {
      return;
    }
    event.preventDefault();

    var value = this.value;
    var start = this.selectionStart;
    var end = this.selectionEnd;
    var multiLine = value.substring(start, end).indexOf('\n') !== -1;

    if (!multiLine) {
      if (event.shiftKey) {
        var lineStart = value.lastIndexOf('\n', start - 1) + 1;
        var lineText = value.substring(lineStart, start);
        var match = lineText.match(/^\t|^ {1,2}/);
        var removed = match ? match[0].length : 0;
        if (removed > 0) {
          this.value = value.substring(0, lineStart) + value.substring(lineStart + removed);
          this.selectionStart = this.selectionEnd = start - removed;
        }
      } else {
        this.value = value.substring(0, start) + '\t' + value.substring(end);
        this.selectionStart = this.selectionEnd = start + 1;
      }
    } else {
      // Selección multi-línea: indenta/desindenta cada línea completa del
      // bloque (como en un editor de código real) y deja el bloque entero
      // seleccionado.
      var blockStart = value.lastIndexOf('\n', start - 1) + 1;
      var nextNewline = value.indexOf('\n', end);
      var blockEnd = nextNewline === -1 ? value.length : nextNewline;
      var lines = value.substring(blockStart, blockEnd).split('\n');

      var newLines = event.shiftKey
        ? lines.map(function(line) {
            var m = line.match(/^\t|^ {1,2}/);
            return m ? line.substring(m[0].length) : line;
          })
        : lines.map(function(line) { return '\t' + line; });

      var newBlock = newLines.join('\n');
      this.value = value.substring(0, blockStart) + newBlock + value.substring(blockEnd);
      this.selectionStart = blockStart;
      this.selectionEnd = blockStart + newBlock.length;
    }

    // Mutar .value a mano no dispara 'input' de forma nativa; se despacha uno
    // sintético para que listeners ya existentes (ej. el gutter de números de
    // línea) se refresquen solos, sin que este helper necesite saber de ellos.
    this.dispatchEvent(new Event('input'));
  });
}


// Versión de la app (version.py), también en un <meta> de la página.
function appVersion() {
  var meta = document.querySelector('meta[name="app-version"]');
  return meta ? meta.content : '';
}


// -- Límite de subida -----------------------------------------------------------
// El servidor lo deja en <meta name="max-upload-mb"> (routes/app/system.py). Se
// comprueba aquí antes de subir para no esperar a mandar varios GB y que el
// servidor los rechace al final; el servidor lo vuelve a comprobar igualmente.
function uploadLimitMb() {
  var meta = document.querySelector('meta[name="max-upload-mb"]');
  return meta ? parseInt(meta.content, 10) || 0 : 0;
}

// Devuelve true si se puede subir; si no, avisa y devuelve false.
function checkUploadSize(files) {
  var limitMb = uploadLimitMb();
  if (!limitMb) {
    return true;
  }
  var list = files.length !== undefined ? Array.prototype.slice.call(files) : [files];
  var tooBig = list.filter(function(f) { return f.size > limitMb * 1024 * 1024; });
  if (!tooBig.length) {
    return true;
  }
  var limitText = limitMb >= 1024 ? (limitMb / 1024) + ' GB' : limitMb + ' MB';
  showAlert(t('«{name}» ocupa {size} y el límite de subida es de {limit}. Un administrador puede cambiarlo en Configuración → Constantes → Subidas.',
    { name: tooBig[0].name, size: formatBytes(tooBig[0].size), limit: limitText }), '⚠️');
  return false;
}


// -- Dialog (alert / confirm) -------------------------------------------------
function showAlert(msg, icon) {
  var overlay = document.getElementById('dialog-overlay');
  document.getElementById('dialog-icon').innerHTML = emojiIcon(icon || 'ℹ️');
  document.getElementById('dialog-title').textContent = t('Aviso');
  document.getElementById('dialog-msg').textContent = msg;
  var btns = document.getElementById('dialog-buttons');
  btns.innerHTML = '<button type="button" id="dialog-ok">' + t('Aceptar') + '</button>';
  document.getElementById('dialog-ok').addEventListener('click', function() {
    overlay.classList.remove('show');
  });
  openDialogOverlay(overlay);
}

// Si el diálogo ya estaba abierto (una confirmación que encadena otra), los
// botones son nuevos y el foco se habría quedado en el que ya no existe.
function openDialogOverlay(overlay) {
  overlay.classList.add('show');
  setTimeout(function() { focusInsideModal(overlay); }, 0);
}

// options es opcional: { icon, confirmLabel, cancelLabel, tone, onCancel }
// (tone: 'red' por defecto, 'accent' o 'yellow'; ver .btn-tone-* en base.css)
// — por defecto se comporta igual que antes (confirmación destructiva en
// rojo), pero permite reusar el mismo diálogo para acciones no destructivas
// (p.ej. "¿reiniciar la app ahora o más tarde?") con textos y color propios.
function showConfirm(title, msg, onConfirm, options) {
  options = options || {};
  var overlay = document.getElementById('dialog-overlay');
  document.getElementById('dialog-icon').innerHTML = emojiIcon(options.icon || '⚠️');
  document.getElementById('dialog-title').textContent = title;
  var msgBox = document.getElementById('dialog-msg');
  msgBox.textContent = msg;
  if (options.link) {
    // Un enlace bajo el texto (p. ej. la EULA de Minecraft), en otra pestaña.
    var link = document.createElement('a');
    link.href = options.link.href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.className = 'dialog-link';
    link.textContent = options.link.label;
    msgBox.appendChild(document.createElement('br'));
    msgBox.appendChild(link);
  }
  var btns = document.getElementById('dialog-buttons');
  var tone = options.tone || 'red';
  btns.innerHTML = '<button type="button" class="btn-secondary" id="dialog-cancel">' + escHtml(options.cancelLabel || t('Cancelar')) + '</button>'
    + '<button type="button" id="dialog-ok" class="btn-tone-' + tone + '">' + escHtml(options.confirmLabel || t('Confirmar')) + '</button>';
  document.getElementById('dialog-cancel').addEventListener('click', function() {
    overlay.classList.remove('show');
    if (options.onCancel) {
      options.onCancel();
    }
  });
  document.getElementById('dialog-ok').addEventListener('click', function() {
    overlay.classList.remove('show');
    if (onConfirm) {
      onConfirm();
    }
  });
  openDialogOverlay(overlay);
}

// Pulsar fuera del diálogo es lo mismo que «Cancelar» (con su onCancel).
document.getElementById('dialog-overlay').addEventListener('click', function(event) {
  if (event.target === this) {
    var cancel = document.getElementById('dialog-cancel') || document.getElementById('dialog-ok');
    if (cancel) {
      cancel.click();
    } else {
      this.classList.remove('show');
    }
  }
});


// -- Overlay de reinicio: bloquea toda la app hasta que vuelva a responder ----
// El estado real ("¿está reiniciando?") vive en sysmon.js (beginRestartWatch),
// que ya corre siempre en segundo plano desde que carga la página -- aquí solo
// las funciones de mostrar/ocultar, para que cualquier archivo pueda usarlas
// sin duplicar el overlay ni su poll.
function showRestartOverlay(title, sub) {
  document.getElementById('restart-overlay-title').textContent = title || t('La app se está reiniciando…');
  document.getElementById('restart-overlay-sub').textContent = sub || t('Esto puede tardar unos segundos. No cierres esta pestaña.');
  document.getElementById('restart-overlay').classList.add('show');
}

function hideRestartOverlay() {
  document.getElementById('restart-overlay').classList.remove('show');
}


// -- Toast --------------------------------------------------------------------
// Cada aviso es un elemento propio dentro de #toast: si llegan dos seguidos se
// apilan y cada uno desaparece a su tiempo (antes el segundo pisaba al primero
// y el temporizador del primero ocultaba el segundo antes de tiempo). Los de
// error duran algo más, que suelen traer texto que hay que leer.
var TOAST_MAX = 4;

function showToast(msg, type) {
  var stack = document.getElementById('toast');
  var toastEl = document.createElement('div');
  toastEl.className = 'toast' + (type ? ' ' + type : '');
  toastEl.textContent = msg;
  stack.appendChild(toastEl);
  while (stack.children.length > TOAST_MAX) {
    stack.removeChild(stack.firstChild);
  }
  requestAnimationFrame(function() {
    toastEl.classList.add('show');
  });
  if (type === 'error') {
    playSound('error');
  } else if (type === 'success') {
    playSound('success');
  }
  setTimeout(function() {
    toastEl.classList.remove('show');
    setTimeout(function() {
      if (toastEl.parentNode) {
        toastEl.parentNode.removeChild(toastEl);
      }
    }, 300);
  }, type === 'error' ? 5000 : 3000);
}


// -- Modales: Escape, foco y Tab ----------------------------------------------
// Vale para todos los .modal-overlay sin que cada uno tenga que hacer nada:
// - Escape cierra el de más arriba pulsando su propio botón de cerrar (o el
//   «Cancelar» del diálogo), así se respetan las comprobaciones que ya tenga
//   ese botón (cambios sin guardar, operación en curso...).
// - Al abrirse se lleva el foco dentro; al cerrarse vuelve al elemento que
//   lo tenía antes (normalmente el botón que lo abrió).
// - Tab y Mayús+Tab no se salen del modal de arriba.
var FOCUSABLE_SELECTOR = 'button:not([disabled]), [href], input:not([disabled]):not([type="hidden"]), '
  + 'select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

function topModal() {
  var open = document.querySelectorAll('.modal-overlay.show');
  return open.length ? open[open.length - 1] : null;
}

function visibleFocusables(container) {
  return Array.prototype.filter.call(container.querySelectorAll(FOCUSABLE_SELECTOR), function(el) {
    return el.offsetParent !== null || el === document.activeElement;
  });
}

function focusInsideModal(overlay) {
  var target;
  if (overlay.id === 'dialog-overlay') {
    // En una confirmación el foco va a «Cancelar»: un Enter despistado no
    // debe borrar nada.
    target = document.getElementById('dialog-cancel') || document.getElementById('dialog-ok');
  } else {
    target = overlay.querySelector('[autofocus]')
      || visibleFocusables(overlay).filter(function(el) {
        return /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName);
      })[0]
      || overlay.querySelector('.modal-close');
  }
  if (target) {
    target.focus({ preventScroll: true });
  }
}

function closeTopModal(overlay) {
  if (overlay.id === 'dialog-overlay') {
    var cancel = document.getElementById('dialog-cancel') || document.getElementById('dialog-ok');
    if (cancel) {
      cancel.click();
    }
    return;
  }
  var closeBtn = overlay.querySelector('.modal-close');
  if (closeBtn) {
    closeBtn.click();
  } else {
    overlay.classList.remove('show');
  }
}

// Ids para enlazar etiquetas y títulos (aria-labelledby). Antes de
// watchModals, que ya los usa al cargar.
var a11yIdCounter = 0;

function ensureId(el, prefix) {
  if (!el.id) {
    a11yIdCounter += 1;
    el.id = prefix + '-' + a11yIdCounter;
  }
  return el.id;
}

(function watchModals() {
  var observer = new MutationObserver(function(mutations) {
    mutations.forEach(function(mutation) {
      var overlay = mutation.target;
      var isOpen = overlay.classList.contains('show');
      if (isOpen && !overlay._modalOpen) {
        overlay._modalOpen = true;
        var active = document.activeElement;
        overlay._returnFocus = active && !overlay.contains(active) ? active : null;
        setTimeout(function() { focusInsideModal(overlay); }, 0);
      } else if (!isOpen && overlay._modalOpen) {
        overlay._modalOpen = false;
        var back = overlay._returnFocus;
        overlay._returnFocus = null;
        if (back && document.contains(back) && !topModal()) {
          back.focus({ preventScroll: true });
        }
      }
    });
  });
  document.querySelectorAll('.modal-overlay').forEach(function(overlay) {
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    // Nombre del diálogo para los lectores de pantalla: el título de su
    // cabecera (sin esto se anunciaba solo «diálogo»).
    var title = overlay.querySelector('.modal-header .dialog-title, .modal-header .modal-path');
    if (title && !overlay.hasAttribute('aria-labelledby')) {
      overlay.setAttribute('aria-labelledby', ensureId(title, 'dlg'));
    }
    observer.observe(overlay, { attributes: true, attributeFilter: ['class'] });
  });
})();

document.addEventListener('keydown', function(event) {
  var overlay = topModal();
  if (!overlay) {
    return;
  }
  if (event.key === 'Escape') {
    event.preventDefault();
    closeTopModal(overlay);
    return;
  }
  if (event.key === 'Tab') {
    var items = visibleFocusables(overlay);
    if (!items.length) {
      return;
    }
    var first = items[0];
    var last = items[items.length - 1];
    if (!overlay.contains(document.activeElement)) {
      event.preventDefault();
      first.focus();
    } else if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }
});


// -- Interruptores y etiquetas accesibles -------------------------------------
// Los interruptores (.toggle-track) son <div>: aquí se les da role="switch",
// foco con Tab, Espacio/Enter para cambiarlos y aria-checked al día. Y cada
// etiqueta de campo (.prop-label, .field-label) se enlaza con su control, que
// así se enfoca al pulsar el texto y los lectores de pantalla saben qué es.
// Un MutationObserver lo aplica también a lo que se pinta después (formulario
// de config de mods, RAM...), sin que cada render tenga que acordarse.

function enhanceToggle(track) {
  if (track.dataset.a11y) {
    return;
  }
  track.dataset.a11y = '1';
  track.setAttribute('role', 'switch');
  if (!track.hasAttribute('tabindex')) {
    track.tabIndex = 0;
  }
  track.setAttribute('aria-checked', track.classList.contains('on') ? 'true' : 'false');
  if (!track.hasAttribute('aria-label') && !track.hasAttribute('aria-labelledby')) {
    // En una fila «interruptor + texto» el texto es el span de al lado.
    var row = track.closest('.toggle-row');
    var text = row && row.querySelector('span:not(.ram-info)');
    if (text) {
      track.setAttribute('aria-labelledby', ensureId(text, 'lbl'));
    }
  }
}

function linkFieldLabel(label) {
  if (label.htmlFor || label.dataset.a11y) {
    return;
  }
  label.dataset.a11y = '1';
  var field = label.parentElement;
  var control = field && field.querySelector('input:not([type="hidden"]), select, textarea, .toggle-track');
  if (!control) {
    return;
  }
  if (control.classList.contains('toggle-track')) {
    control.setAttribute('aria-labelledby', ensureId(label, 'lbl'));
    // Pulsar el texto de un interruptor también lo cambia, como en un checkbox.
    label.addEventListener('click', function() { control.click(); });
  } else if (label.tagName === 'LABEL') {
    label.htmlFor = ensureId(control, 'fld');
  } else {
    control.setAttribute('aria-labelledby', ensureId(label, 'lbl'));
  }
}

function enhanceA11y(root) {
  if (!root.querySelectorAll) {
    return;
  }
  if (root.matches && root.matches('.toggle-track')) {
    enhanceToggle(root);
  }
  root.querySelectorAll('.toggle-track').forEach(enhanceToggle);
  root.querySelectorAll('.prop-label, .field-label').forEach(linkFieldLabel);
}

document.addEventListener('keydown', function(event) {
  var track = event.target.closest && event.target.closest('.toggle-track[role="switch"]');
  if (track && (event.key === ' ' || event.key === 'Enter')) {
    event.preventDefault();
    track.click();
  }
});

(function watchA11y() {
  enhanceA11y(document.body);
  new MutationObserver(function(mutations) {
    mutations.forEach(function(mutation) {
      if (mutation.type === 'attributes') {
        var track = mutation.target;
        if (track.classList.contains('toggle-track')) {
          track.setAttribute('aria-checked', track.classList.contains('on') ? 'true' : 'false');
        }
        return;
      }
      mutation.addedNodes.forEach(function(node) {
        if (node.nodeType === 1) {
          enhanceA11y(node);
        }
      });
    });
  }).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['class'] });
})();


// -- Cambios sin guardar ------------------------------------------------------
// Cada formulario que se puede quedar a medias se registra con
// registerUnsaved(): un nombre para el aviso, una función que dice si hay
// cambios y otra que los descarta. Antes de cambiar de página, de modpack o
// de pestaña (o de cerrar el editor) se llama a confirmLeave(): si hay
// cambios pregunta, y si no sigue directamente. Al recargar o cerrar la
// pestaña del navegador avisa el propio navegador.
var unsavedSources = {};

function registerUnsaved(key, label, isDirty, discard) {
  unsavedSources[key] = { label: label, isDirty: isDirty, discard: discard };
}

function dirtySources(keys) {
  return (keys || Object.keys(unsavedSources)).map(function(key) {
    return unsavedSources[key];
  }).filter(function(source) {
    return source && source.isDirty();
  });
}

// keys (opcional): solo mirar esos formularios, p.ej. ['editor'] al cerrar el
// editor de archivos. onCancel (opcional): si el usuario decide quedarse.
function confirmLeave(proceed, keys, onCancel) {
  var dirty = dirtySources(keys);
  if (!dirty.length) {
    proceed();
    return;
  }
  var names = joinList(dirty.map(function(source) { return t(source.label); }));
  showConfirm(
    t('Hay cambios sin guardar'),
    t('Tienes cambios sin guardar en {names}. Si sigues, se perderán.', { names: names }),
    function() {
      dirty.forEach(function(source) {
        if (source.discard) {
          source.discard();
        }
      });
      proceed();
    },
    { confirmLabel: t('Descartar cambios'), cancelLabel: t('Seguir editando'), onCancel: onCancel }
  );
}

window.addEventListener('beforeunload', function(event) {
  if (dirtySources().length) {
    event.preventDefault();
    event.returnValue = '';
  }
});

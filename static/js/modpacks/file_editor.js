// Modal de edición de archivos (config de mods, KubeJS, archivos de mundo).
//
// El backend entiende cada formato (services/modpacks/config_formats.py) y
// devuelve el formulario ya montado: tipo, valor, por defecto, rango y
// valores permitidos de cada campo. Aquí solo se pinta y se recogen los
// cambios ({id: valor}); al guardar los aplica el servidor tocando solo esos
// valores, comprobando antes que el archivo sigue siendo válido y que nadie
// lo ha cambiado desde que se abrió.

var cfgFormMode = 'form';   // 'form' o 'raw'
var cfgDoc = null;          // formulario del texto cfgRawText (o null si no hay)
var cfgFields = {};         // id -> campo de cfgDoc
var cfgChanges = {};        // id -> valor nuevo (solo los tocados)
var cfgFieldErrors = {};    // id -> mensaje (validación en vivo)
var cfgRawText = '';        // texto del que sale cfgDoc
var editorFile = null;      // { type, path, root, mtime, hasBackup }
// Texto del archivo tal y como se cargó o se guardó por última vez (null
// mientras carga): si el editor tiene otra cosa, hay cambios sin guardar.
var editorBaseline = null;

var CFG_TYPE_LABELS = {
  boolean: 'sí/no', integer: 'entero', float: 'decimal', string: 'texto', list: 'lista', enum: 'opciones'
};

function cfgTypeLabel(type) {
  return t(CFG_TYPE_LABELS[type] || type);
}

function editorEndpoint(type) {
  return type === 'kjs' ? '/kubejs-file' : (type === 'wf' ? '/world-file' : '/config-file');
}

function editorFileName() {
  return editorFile ? editorFile.path.split('/').pop() : '';
}

// -- Comprobar valores (lo mismo que comprueba el servidor) ---------------------
var CFG_INT_RE = /^[+-]?\d+$/;
var CFG_FLOAT_RE = /^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/;

function cfgFmtNum(value) {
  return String(value);
}

function checkScalar(kind, value, key) {
  if (kind === 'boolean' && value !== 'true' && value !== 'false') {
    return t('«{key}» tiene que ser true o false', { key: key });
  }
  if (kind === 'integer' && !CFG_INT_RE.test(value)) {
    return t('«{key}» tiene que ser un número entero', { key: key });
  }
  if (kind === 'float' && !CFG_FLOAT_RE.test(value) && ['inf', '-inf', 'nan', 'infinity', '-infinity'].indexOf(value.toLowerCase()) === -1) {
    return t('«{key}» tiene que ser un número', { key: key });
  }
  return null;
}

function checkFieldValue(field, value) {
  var key = field.key;
  if (field.type === 'list') {
    for (var i = 0; i < value.length; i++) {
      if (field.elem_type !== 'string' && checkScalar(field.elem_type, value[i].trim(), key)) {
        return t('«{key}»: hay un elemento de la lista que no es válido ({item})', { key: key, item: value[i] });
      }
    }
    return null;
  }
  if (field.type === 'integer' || field.type === 'float' || field.type === 'boolean') {
    var error = checkScalar(field.type, value.trim(), key);
    if (error) {
      return error;
    }
  }
  if (field.type === 'enum' && field.allowed.indexOf(value) === -1) {
    return t('«{key}» tiene que ser uno de: {values}', { key: key, values: field.allowed.join(', ') });
  }
  if ((field.type === 'integer' || field.type === 'float') && field.range) {
    var number = parseFloat(value);
    var range = field.range;
    var lo = range.min, hi = range.max;
    var tooLow = lo !== undefined && lo !== null && (number < lo || (range.min_excl && number === lo));
    var tooHigh = hi !== undefined && hi !== null && (number > hi || (range.max_excl && number === hi));
    if (tooLow || tooHigh) {
      if (lo !== undefined && lo !== null && hi !== undefined && hi !== null && !range.min_excl && !range.max_excl) {
        return t('«{key}» tiene que estar entre {min} y {max}', { key: key, min: cfgFmtNum(lo), max: cfgFmtNum(hi) });
      }
      if (tooLow) {
        return range.min_excl
          ? t('«{key}» tiene que ser mayor que {min}', { key: key, min: cfgFmtNum(lo) })
          : t('«{key}» no puede ser menor que {min}', { key: key, min: cfgFmtNum(lo) });
      }
      return range.max_excl
        ? t('«{key}» tiene que ser menor que {max}', { key: key, max: cfgFmtNum(hi) })
        : t('«{key}» no puede ser mayor que {max}', { key: key, max: cfgFmtNum(hi) });
    }
  }
  return null;
}

function sameValue(field, a, b) {
  if (field.type === 'list') {
    return JSON.stringify(a.map(function(x) { return String(x).trim(); }))
      === JSON.stringify(b.map(function(x) { return String(x).trim(); }));
  }
  if (field.type === 'integer' || field.type === 'float') {
    var fa = parseFloat(a), fb = parseFloat(b);
    return !isNaN(fa) && fa === fb && CFG_FLOAT_RE.test(String(a).trim());
  }
  return String(a) === String(b);
}

function currentFieldValue(field) {
  return Object.prototype.hasOwnProperty.call(cfgChanges, field.id) ? cfgChanges[field.id] : field.value;
}

function isNonDefault(field) {
  return field.default_value !== null && field.default_value !== undefined
    && !sameValue(field, currentFieldValue(field), field.default_value);
}

// -- Pintar el formulario -------------------------------------------------------
function fieldInputHtml(field, inputId) {
  var value = currentFieldValue(field);
  var common = ' id="' + inputId + '" data-fid="' + field.id + '" aria-labelledby="' + inputId + '_label"';
  if (field.type === 'boolean') {
    var isOn = value === 'true';
    return '<div class="cfg-toggle-row">'
      + '<div class="toggle-track' + (isOn ? ' on' : '') + '" role="switch" tabindex="0" aria-checked="' + isOn + '"' + common + '>'
      + '<div class="toggle-thumb"></div></div>'
      + '<span class="text-muted text-sm">' + (isOn ? 'true' : 'false') + '</span></div>';
  }
  if (field.type === 'enum') {
    return '<select class="cfg-input"' + common + '>' + field.allowed.map(function(option) {
      return '<option value="' + escHtml(option) + '"' + (option === value ? ' selected' : '') + '>' + escHtml(option) + '</option>';
    }).join('') + '</select>';
  }
  if (field.type === 'list') {
    var rows = value.map(function(item, index) {
      return '<div class="cfg-list-row">'
        + '<input type="text" class="cfg-list-item" data-fid="' + field.id + '" data-index="' + index + '" value="' + escHtml(item) + '"'
        + ' aria-label="' + escHtml(t('Elemento {n} de {key}', { n: index + 1, key: field.key })) + '">'
        + '<button type="button" class="cfg-list-remove btn-icon" data-fid="' + field.id + '" data-index="' + index + '"'
        + ' aria-label="' + escHtml(t('Quitar')) + '" title="' + escHtml(t('Quitar')) + '"><svg class="icon" aria-hidden="true"><use href="#i-x"/></svg></button>'
        + '</div>';
    }).join('');
    return '<div class="cfg-list"' + common + '>' + (rows || '<div class="cfg-list-empty">' + t('Lista vacía') + '</div>') + '</div>'
      + '<button type="button" class="cfg-list-add btn-secondary btn-sm" data-fid="' + field.id + '">' + t('Añadir elemento') + '</button>';
  }
  if (field.type === 'string' && value.indexOf('\n') !== -1) {
    return '<textarea class="cfg-list-input"' + common + '>' + escHtml(value) + '</textarea>';
  }
  var numeric = field.type === 'integer' || field.type === 'float';
  return '<input type="text" class="cfg-input' + (numeric ? ' cfg-input-num' : '') + '"' + common
    + (numeric ? ' inputmode="decimal"' : '') + ' value="' + escHtml(value) + '" spellcheck="false">';
}

function fieldHtml(field) {
  var inputId = 'cfg_f' + field.id;
  var changed = Object.prototype.hasOwnProperty.call(cfgChanges, field.id);
  var nonDefault = isNonDefault(field);
  var html = '<div class="cfg-field' + (changed ? ' is-changed' : '') + '" data-fid="' + field.id + '" data-line="' + field.line + '">';
  html += '<div class="cfg-field-header">'
    + '<span class="cfg-field-key" id="' + inputId + '_label">' + escHtml(field.key) + '</span>'
    + '<span class="cfg-field-type">' + escHtml(cfgTypeLabel(field.type === 'list' ? 'list' : field.type)) + '</span>';
  if (changed) {
    html += '<span class="cfg-badge cfg-badge-changed">' + t('sin guardar') + '</span>';
  } else if (nonDefault) {
    html += '<span class="cfg-badge" title="' + escHtml(t('No es el valor por defecto')) + '">' + t('cambiado') + '</span>';
  }
  if (nonDefault) {
    html += '<button type="button" class="cfg-reset" data-fid="' + field.id + '">' + t('Restablecer') + '</button>';
  }
  html += '</div>';
  if (field.desc) {
    html += '<div class="cfg-field-desc">' + escHtml(field.desc) + '</div>';
  }
  html += fieldInputHtml(field, inputId);
  html += '<div class="cfg-field-error" id="' + inputId + '_error"' + (cfgFieldErrors[field.id] ? '' : ' hidden') + '>'
    + escHtml(cfgFieldErrors[field.id] || '') + '</div>';
  if (field.default !== null || field.range_text || (field.type === 'enum' && field.allowed)) {
    var meta = [];
    if (field.default !== null) {
      meta.push(t('Por defecto:') + ' <span>' + escHtml(field.default) + '</span>');
    }
    if (field.range_text) {
      meta.push(t('Rango:') + ' <span>' + escHtml(field.range_text) + '</span>');
    }
    html += '<div class="cfg-field-meta">' + meta.join(' &nbsp;·&nbsp; ') + '</div>';
  }
  return html + '</div>';
}

function fieldMatchesFilter(field, filter, onlyModified) {
  if (onlyModified && !isNonDefault(field) && !Object.prototype.hasOwnProperty.call(cfgChanges, field.id)) {
    return false;
  }
  if (!filter) {
    return true;
  }
  return (field.key + ' ' + field.section + ' ' + field.desc).toLowerCase().indexOf(filter) !== -1;
}

function renderConfigForm() {
  var el = document.getElementById('cfg-form-content');
  var sections = cfgDoc ? cfgDoc.sections : [];
  if (!sections.length) {
    el.innerHTML = '<p class="empty-msg">' + t('No se pudieron detectar campos en este archivo.') + '</p>';
    return;
  }
  var filter = document.getElementById('cfg-field-filter').value.trim().toLowerCase();
  var onlyModified = document.getElementById('cfg-only-modified').checked;
  var html = '';
  var shown = 0;
  sections.forEach(function(section) {
    var fieldsHtml = section.fields.filter(function(field) {
      return fieldMatchesFilter(field, filter, onlyModified);
    }).map(function(field) {
      shown++;
      return fieldHtml(field);
    }).join('');
    if (fieldsHtml) {
      html += '<div class="cfg-section"><div class="cfg-section-title">'
        + escHtml(section.name || t('General')) + '</div>' + fieldsHtml + '</div>';
    }
  });
  el.innerHTML = shown ? html : '<p class="empty-msg">' + t('Ningún campo coincide con el filtro.') + '</p>';
}

// Vuelve a pintar un solo campo (tras cambiarlo), sin perder el foco si se escribe en él.
function refreshField(fieldId, keepFocus) {
  var field = cfgFields[fieldId];
  var box = document.querySelector('.cfg-field[data-fid="' + fieldId + '"]');
  if (!field || !box) {
    return;
  }
  if (keepFocus) {
    var changed = Object.prototype.hasOwnProperty.call(cfgChanges, field.id);
    box.classList.toggle('is-changed', changed);
    var errorBox = document.getElementById('cfg_f' + fieldId + '_error');
    errorBox.hidden = !cfgFieldErrors[fieldId];
    errorBox.textContent = cfgFieldErrors[fieldId] || '';
    var input = document.getElementById('cfg_f' + fieldId);
    if (input) {
      input.classList.toggle('is-invalid', !!cfgFieldErrors[fieldId]);
    }
    return;
  }
  var wrapper = document.createElement('div');
  wrapper.innerHTML = fieldHtml(field);
  box.replaceWith(wrapper.firstChild);
}

function setFieldValue(fieldId, value, keepFocus) {
  var field = cfgFields[fieldId];
  if (!field) {
    return;
  }
  if (sameValue(field, value, field.value) && (field.type !== 'list' || value.length === field.value.length)) {
    delete cfgChanges[fieldId];
  } else {
    cfgChanges[fieldId] = value;
  }
  var error = checkFieldValue(field, value);
  if (error) {
    cfgFieldErrors[fieldId] = error;
  } else {
    delete cfgFieldErrors[fieldId];
  }
  refreshField(fieldId, keepFocus);
}

function listValueFromDom(fieldId) {
  var items = document.querySelectorAll('.cfg-list-item[data-fid="' + fieldId + '"]');
  return Array.prototype.map.call(items, function(input) { return input.value; });
}

var formContent = document.getElementById('cfg-form-content');
formContent.addEventListener('input', function(event) {
  var target = event.target;
  if (target.classList.contains('cfg-list-item')) {
    setFieldValue(target.dataset.fid, listValueFromDom(target.dataset.fid), true);
    return;
  }
  if (target.dataset.fid && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA')) {
    setFieldValue(target.dataset.fid, target.value, true);
  }
});
formContent.addEventListener('change', function(event) {
  var target = event.target;
  if (target.tagName === 'SELECT' && target.dataset.fid) {
    setFieldValue(target.dataset.fid, target.value, false);
  } else if (target.dataset.fid && !target.classList.contains('cfg-list-item')) {
    // Al salir del campo se repinta entero (insignias y «Restablecer» al día).
    refreshField(target.dataset.fid, false);
  }
});
function toggleBoolean(track) {
  var fieldId = track.dataset.fid;
  setFieldValue(fieldId, currentFieldValue(cfgFields[fieldId]) === 'true' ? 'false' : 'true', false);
  var again = document.getElementById('cfg_f' + fieldId);
  if (again) {
    again.focus();
  }
}
formContent.addEventListener('click', function(event) {
  var track = event.target.closest('.toggle-track[data-fid]');
  if (track) {
    toggleBoolean(track);
    return;
  }
  var reset = event.target.closest('.cfg-reset');
  if (reset) {
    var field = cfgFields[reset.dataset.fid];
    setFieldValue(field.id, field.type === 'list' ? field.default_value.slice() : field.default_value, false);
    return;
  }
  var add = event.target.closest('.cfg-list-add');
  if (add) {
    var list = currentFieldValue(cfgFields[add.dataset.fid]).slice();
    list.push('');
    setFieldValue(add.dataset.fid, list, false);
    var inputs = document.querySelectorAll('.cfg-list-item[data-fid="' + add.dataset.fid + '"]');
    if (inputs.length) {
      inputs[inputs.length - 1].focus();
    }
    return;
  }
  var remove = event.target.closest('.cfg-list-remove');
  if (remove) {
    var items = currentFieldValue(cfgFields[remove.dataset.fid]).slice();
    items.splice(parseInt(remove.dataset.index, 10), 1);
    setFieldValue(remove.dataset.fid, items, false);
  }
});
formContent.addEventListener('keydown', function(event) {
  var track = event.target.closest('.toggle-track[data-fid]');
  if (track && (event.key === ' ' || event.key === 'Enter')) {
    event.preventDefault();
    toggleBoolean(track);
  }
});
document.getElementById('cfg-field-filter').addEventListener('input', renderConfigForm);
document.getElementById('cfg-only-modified').addEventListener('change', renderConfigForm);

function loadDoc(doc, text) {
  // Sin ningún campo (p. ej. un archivo que solo tiene comentarios) no hay formulario que enseñar.
  cfgDoc = doc && doc.format && !doc.error && !doc.too_big && doc.sections.length ? doc : null;
  cfgRawText = text;
  cfgFields = {};
  cfgChanges = {};
  cfgFieldErrors = {};
  if (cfgDoc) {
    cfgDoc.sections.forEach(function(section) {
      section.fields.forEach(function(field) {
        cfgFields[field.id] = field;
      });
    });
  }
  var hasDefaults = Object.keys(cfgFields).some(function(id) { return cfgFields[id].default_value !== null; });
  document.getElementById('cfg-only-modified-label').style.display = hasDefaults ? '' : 'none';
}

// -- Avisos del editor ----------------------------------------------------------
function renderNotes(notes, doc) {
  var html = '';
  (notes || []).forEach(function(note) {
    if (note.kind === 'overridden') {
      html += noticeHtml('warn', escHtml(t('Este archivo no se usa: el mundo activo tiene su propia copia en {path}, que es la que manda. Edita esa.', { path: note.path })));
    } else if (note.kind === 'client') {
      html += noticeHtml('info', escHtml(t('Es config de cliente: en el servidor no tiene efecto. Para cambiarla, cada jugador la edita en su juego.')));
    } else if (note.kind === 'defaultconfigs') {
      html += noticeHtml('info', escHtml(t('Plantilla: se copia a los mundos nuevos. Cambiarla no afecta al mundo que ya existe.')));
    } else if (note.kind === 'stub') {
      html += noticeHtml('info', escHtml(t('Este archivo solo avisa de que la config se ha movido: la de verdad está en config/.')));
    }
  });
  if (doc && doc.format && doc.error) {
    html += noticeHtml('warn', escHtml(doc.error.line
      ? t('No se puede mostrar como formulario: el archivo tiene un error en la línea {line} ({message}).', { line: doc.error.line, message: t(doc.error.message) })
      : t('No se puede mostrar como formulario: {message}.', { message: t(doc.error.message) })));
  } else if (doc && doc.too_big) {
    html += noticeHtml('info', escHtml(t('Tiene {n} campos, demasiados para el formulario: edítalo como texto.', { n: doc.field_count })));
  }
  document.getElementById('editor-notes').innerHTML = html;
}

function showEditorAlert(html, kind) {
  var box = document.getElementById('editor-alert');
  box.innerHTML = html ? noticeHtml(kind || 'error', html) : '';
}

// -- Cambiar entre formulario y texto ----------------------------------------
function updateModeButtons() {
  var isForm = cfgFormMode === 'form' && cfgDoc;
  document.getElementById('cfg-form-view').style.display = isForm ? 'block' : 'none';
  document.getElementById('cfg-raw-view').style.display = isForm ? 'none' : 'flex';
  document.getElementById('cfg-btn-form').classList.toggle('active', !!isForm);
  document.getElementById('cfg-btn-raw').classList.toggle('active', !isForm);
  document.getElementById('cfg-form-tools').style.display = isForm ? '' : 'none';
  var hint = document.getElementById('cfg-mode-hint');
  hint.textContent = cfgDoc ? cfgDoc.format_label : '';
  // «Línea X de Y» solo tiene sentido con el texto a la vista.
  document.getElementById('line-info').style.visibility = isForm ? 'hidden' : '';
}

function hasErrors() {
  return Object.keys(cfgFieldErrors).length > 0;
}

// Texto del formulario con los cambios aplicados (lo hace el servidor, que es
// quien sabe escribir cada formato).
function formTextWithChanges() {
  if (!Object.keys(cfgChanges).length) {
    return Promise.resolve(cfgRawText);
  }
  var form = new FormData();
  form.append('filename', editorFileName());
  form.append('content', cfgRawText);
  form.append('changes', changesPayload());
  return apiJson('/api/config-format/apply', { method: 'POST', body: form }).then(function(result) {
    if (!result.ok) {
      applyFieldErrors(result.data.field_errors);
      throw new Error(result.data.detail || t('No se pudo aplicar el cambio'));
    }
    return result.data.content;
  });
}

// Cada cambio lleva su sección y clave: si el archivo cambió por detrás, el
// servidor comprueba que el id sigue siendo el mismo campo.
function changesPayload() {
  var payload = {};
  Object.keys(cfgChanges).forEach(function(id) {
    payload[id] = { value: cfgChanges[id], section: cfgFields[id].section, key: cfgFields[id].key };
  });
  return JSON.stringify(payload);
}

function applyFieldErrors(errors) {
  (errors || []).forEach(function(error) {
    if (cfgFields[error.id]) {
      cfgFieldErrors[error.id] = error.message;
      refreshField(error.id, false);
    }
  });
}

function switchToRaw() {
  if (!cfgDoc || cfgFormMode === 'raw') {
    cfgFormMode = 'raw';
    updateModeButtons();
    return Promise.resolve();
  }
  if (hasErrors()) {
    showToast(t('Corrige los campos marcados en rojo antes de seguir'), 'error');
    return Promise.resolve();
  }
  return formTextWithChanges().then(function(text) {
    document.getElementById('config-editor').value = text;
    cfgFormMode = 'raw';
    // Los cambios ya están en el texto: al volver al formulario se lee de nuevo.
    if (text !== cfgRawText) {
      cfgDoc._stale = true;
    }
    updateModeButtons();
    syncLines();
  }).catch(function(error) { showToast(error.message, 'error'); });
}

function switchToForm() {
  if (cfgFormMode === 'form') {
    return Promise.resolve();
  }
  var text = document.getElementById('config-editor').value;
  if (cfgDoc && !cfgDoc._stale && text === cfgRawText) {
    cfgFormMode = 'form';
    updateModeButtons();
    renderConfigForm();
    return Promise.resolve();
  }
  var form = new FormData();
  form.append('filename', editorFileName());
  form.append('content', text);
  return apiJson('/api/config-format/parse', { method: 'POST', body: form }).then(function(result) {
    var doc = result.data;
    if (!result.ok || !doc.format || doc.error || doc.too_big) {
      renderNotes(editorFile.notes, doc);
      return;
    }
    loadDoc(doc, text);
    renderNotes(editorFile.notes, doc);
    cfgFormMode = 'form';
    updateModeButtons();
    renderConfigForm();
  });
}

document.getElementById('cfg-btn-form').addEventListener('click', function() { switchToForm(); });
document.getElementById('cfg-btn-raw').addEventListener('click', function() { switchToRaw(); });


// -- Abrir un archivo -------------------------------------------------------------
document.addEventListener('click', function(event) {
  var item = event.target.closest('.mod-file-item');
  if (!item) {
    return;
  }
  openFile(item.dataset.path, item.dataset.type, item.dataset.root,
    item.dataset.line ? { line: parseInt(item.dataset.line, 10) } : null);
});

function editorPathLabel(type, path, root) {
  if (type === 'kjs') {
    return 'kubejs/' + path;
  }
  if (type === 'wf') {
    return selectedWfWorld + '/' + path;
  }
  if (root === 'serverconfig') {
    return (configRootsInfo.serverconfig ? configRootsInfo.serverconfig.label : 'serverconfig') + '/' + path;
  }
  return (root || 'config') + '/' + path;
}

function fileQuery(type, path, root) {
  var query = '?path=' + encodeURIComponent(path);
  if (type === 'wf') {
    query += '&world_name=' + encodeURIComponent(selectedWfWorld);
  }
  if (type === 'cfg' && root) {
    query += '&root=' + encodeURIComponent(root);
  }
  return query;
}

// options.line: ir a esa línea al abrir (resultados de la búsqueda).
function openFile(path, type, root, options) {
  root = type === 'cfg' ? (root || 'config') : '';
  selectedConfigPath = type + ':' + path;
  editorFile = { type: type, path: path, root: root, mtime: '', hasBackup: false, notes: [] };
  document.querySelectorAll('.mod-file-item').forEach(function(el) {
    el.classList.toggle('selected', el.dataset.path === path && el.dataset.type === type && (el.dataset.root || '') === (type === 'cfg' ? root : el.dataset.root || ''));
  });
  document.getElementById('modal-path').textContent = editorPathLabel(type, path, root);
  document.getElementById('config-editor').value = t('Cargando…');
  editorBaseline = null;
  loadDoc(null, '');
  document.getElementById('cfg-field-filter').value = '';
  document.getElementById('cfg-only-modified').checked = false;
  document.getElementById('editor-notes').innerHTML = '';
  showEditorAlert('');
  var isKjsFile = type === 'kjs';
  document.getElementById('modal-kjs-delete-btn').style.display = isKjsFile ? '' : 'none';
  document.getElementById('modal-kjs-move-btn').style.display = isKjsFile ? '' : 'none';
  document.getElementById('modal-undo-btn').style.display = 'none';
  document.getElementById('kjs-move-form').style.display = 'none';
  document.getElementById('cfg-toolbar').style.display = 'none';
  cfgFormMode = 'raw';
  updateModeButtons();
  document.getElementById('editor-modal').classList.add('show');
  apiJson('/api/modpacks/' + encodeURIComponent(currentModpack) + editorEndpoint(type) + fileQuery(type, path, root))
    .then(function(result) {
      if (!result.ok) {
        // Sin esto, un archivo que ya no existe se abría con «undefined» dentro
        // (y guardar lo escribía así).
        throw new Error(result.data.detail);
      }
      showLoadedFile(result.data, true);
      if (options && options.line) {
        goToLine(options.line);
      }
    })
    .catch(function(error) {
      document.getElementById('config-editor').value = t('# Error al cargar') + (error && error.message ? ': ' + error.message : '');
      syncLines();
    });
}

// Pone en el editor lo que devuelve el servidor al abrir, guardar o deshacer.
function showLoadedFile(data, preferForm) {
  editorFile.mtime = data.mtime || '';
  editorFile.hasBackup = !!data.has_backup;
  if (data.notes) {
    editorFile.notes = data.notes;
  }
  document.getElementById('config-editor').value = data.content;
  loadDoc(data.form, data.content);
  renderNotes(editorFile.notes, data.form);
  document.getElementById('cfg-toolbar').style.display = cfgDoc ? 'flex' : 'none';
  if (preferForm) {
    cfgFormMode = cfgDoc ? 'form' : 'raw';
  } else if (!cfgDoc) {
    cfgFormMode = 'raw';
  }
  updateModeButtons();
  if (cfgFormMode === 'form') {
    var scroll = document.getElementById('cfg-form-view').scrollTop;
    renderConfigForm();
    document.getElementById('cfg-form-view').scrollTop = scroll;
  }
  document.getElementById('modal-undo-btn').style.display = editorFile.hasBackup ? '' : 'none';
  editorBaseline = data.content;
  syncLines();
}

function goToLine(line) {
  if (cfgFormMode === 'form' && cfgDoc) {
    // El campo de esa línea, o el primero que haya justo debajo (la línea
    // encontrada puede ser su comentario).
    var best = null;
    Object.keys(cfgFields).forEach(function(id) {
      var field = cfgFields[id];
      if (field.line >= line && field.line - line <= 8 && (!best || field.line < best.line)) {
        best = field;
      }
    });
    if (best) {
      var box = document.querySelector('.cfg-field[data-fid="' + best.id + '"]');
      if (box) {
        box.scrollIntoView({ block: 'center' });
        box.classList.add('is-flash');
        setTimeout(function() { box.classList.remove('is-flash'); }, 1800);
        return;
      }
    }
    cfgFormMode = 'raw';
    updateModeButtons();
  }
  selectLine(line);
}

function selectLine(line) {
  var textarea = document.getElementById('config-editor');
  var lines = textarea.value.split('\n');
  var start = 0;
  for (var i = 0; i < line - 1 && i < lines.length; i++) {
    start += lines[i].length + 1;
  }
  var end = start + (lines[line - 1] || '').length;
  textarea.focus();
  textarea.setSelectionRange(start, end);
  var lineHeight = parseFloat(getComputedStyle(textarea).lineHeight) || 20;
  textarea.scrollTop = Math.max(0, (line - 5) * lineHeight);
  syncLines();
}


// -- ¿Hay cambios sin guardar? ------------------------------------------------
function editorIsDirty() {
  if (editorBaseline === null) {
    return false;
  }
  if (cfgFormMode === 'form' && cfgDoc) {
    return Object.keys(cfgChanges).length > 0 || cfgRawText !== editorBaseline;
  }
  return document.getElementById('config-editor').value !== editorBaseline;
}

function editorIsOpen() {
  return document.getElementById('editor-modal').classList.contains('show');
}

registerUnsaved('editor', t('el archivo abierto en el editor'),
  function() { return editorIsOpen() && editorIsDirty(); },
  function() { editorBaseline = null; });

// force: cerrar sin preguntar (p.ej. el archivo se acaba de borrar).
function closeModal(force) {
  var close = function() {
    editorBaseline = null;
    document.getElementById('editor-modal').classList.remove('show');
  };
  if (force === true) {
    close();
  } else {
    confirmLeave(close, ['editor']);
  }
}

document.getElementById('modal-close-btn').addEventListener('click', function() { closeModal(); });
document.getElementById('modal-close-btn2').addEventListener('click', function() { closeModal(); });
document.getElementById('editor-modal').addEventListener('click', function(event) {
  if (event.target === this) {
    closeModal();
  }
});


// -- Guardar y deshacer -------------------------------------------------------
function editorForm() {
  var form = new FormData();
  form.append('path', editorFile.path);
  if (editorFile.type === 'wf') {
    form.append('world_name', selectedWfWorld);
  }
  if (editorFile.type === 'cfg') {
    form.append('root', editorFile.root);
  }
  return form;
}

function afterSaveToast(data, message) {
  var isClient = (editorFile.notes || []).some(function(note) { return note.kind === 'client'; });
  if (data.server_running && editorFile.type === 'cfg' && !isClient) {
    showToast(t('{message}. El servidor está encendido: la mayoría de mods leen su config al arrancar, así que reinícialo para asegurarte de que se aplica.', { message: message }), 'success');
  } else if (data.server_running && editorFile.type === 'kjs') {
    showToast(t('{message}. Para que KubeJS lo use, escribe /reload en la consola o reinicia el servidor.', { message: message }), 'success');
  } else {
    showToast(message, 'success');
  }
}

function saveEditor(force) {
  // Sin contenido cargado (aún «Cargando…» o falló al abrirlo) no se guarda:
  // se escribiría ese texto encima del archivo de verdad.
  if (!editorFile || editorBaseline === null) {
    return Promise.resolve();
  }
  if (cfgFormMode === 'form' && cfgDoc && hasErrors()) {
    showToast(t('Corrige los campos marcados en rojo antes de guardar'), 'error');
    return Promise.resolve();
  }
  var form = editorForm();
  form.append('mtime', editorFile.mtime);
  if (force) {
    form.append('force', 'true');
  }
  var prepare;
  if (cfgFormMode === 'form' && cfgDoc && cfgRawText === editorBaseline) {
    // Solo los valores tocados: el servidor los cambia en el archivo y nada más.
    form.append('changes', changesPayload());
    prepare = Promise.resolve();
  } else if (cfgFormMode === 'form' && cfgDoc) {
    prepare = formTextWithChanges().then(function(text) { form.append('content', text); });
  } else {
    form.append('content', document.getElementById('config-editor').value);
    prepare = Promise.resolve();
  }
  showEditorAlert('');
  return prepare.then(function() {
    return apiJson('/api/modpacks/' + encodeURIComponent(currentModpack) + editorEndpoint(editorFile.type), {
      method: 'POST',
      body: form
    });
  }).then(function(result) {
    var data = result.data;
    if (result.ok && data.success) {
      showLoadedFile(data, false);
      afterSaveToast(data, t('Archivo guardado'));
      flashDone(document.getElementById('modal-save-btn'));
      return;
    }
    if (result.status === 409 && data.conflict) {
      showConflict();
      return;
    }
    if (data.field_errors) {
      applyFieldErrors(data.field_errors);
    }
    var html = escHtml(data.detail || t('No se pudo guardar el archivo'));
    if (data.technical) {
      html += '<div class="editor-alert-technical">' + escHtml(data.technical) + '</div>';
    }
    showEditorAlert(html, 'error');
    if (data.line && cfgFormMode === 'raw') {
      selectLine(data.line);
    }
  }).catch(function(error) {
    showToast((error && error.message) || t('No se pudo guardar el archivo'), 'error');
  });
}

function showConflict() {
  // Desde el formulario solo se mandan los valores tocados: se aplican sobre la
  // versión nueva y lo demás se respeta. Con el texto entero, se pisa.
  var fromForm = cfgFormMode === 'form' && cfgDoc && cfgRawText === editorBaseline;
  showEditorAlert(escHtml(fromForm
    ? t('El archivo ha cambiado en el disco desde que lo abriste (puede que lo haya reescrito el propio mod). Si guardas, tus cambios se aplican sobre la versión nueva.')
    : t('El archivo ha cambiado en el disco desde que lo abriste (puede que lo haya reescrito el propio mod). Si guardas, se pierde ese cambio.'))
    + '<div class="editor-alert-actions">'
    + '<button type="button" class="btn-secondary btn-sm" id="editor-conflict-reload">' + t('Volver a cargar (pierdes lo tuyo)') + '</button>'
    + '<button type="button" class="btn-sm btn-tone-red" id="editor-conflict-force">' + t('Guardar de todos modos') + '</button>'
    + '</div>', 'warn');
  document.getElementById('editor-conflict-reload').addEventListener('click', function() {
    editorBaseline = null;
    openFile(editorFile.path, editorFile.type, editorFile.root);
  });
  document.getElementById('editor-conflict-force').addEventListener('click', function() {
    busyWhile(document.getElementById('modal-save-btn'), function() { return saveEditor(true); });
  });
}

document.getElementById('modal-save-btn').addEventListener('click', function() {
  busyWhile(this, function() { return saveEditor(false); });
});

document.getElementById('modal-undo-btn').addEventListener('click', function() {
  if (!editorFile) {
    return;
  }
  var button = this;
  var msg = t('El archivo vuelve a como estaba antes de tu último guardado. Si deshaces otra vez, vuelve a tu versión.');
  if (editorIsDirty()) {
    msg += ' ' + t('Lo que tienes sin guardar en el editor se pierde.');
  }
  showConfirm(t('¿Deshacer el último guardado?'), msg, function() {
    busyWhile(button, function() {
      return apiJson('/api/modpacks/' + encodeURIComponent(currentModpack) + editorEndpoint(editorFile.type) + '/undo', {
        method: 'POST',
        body: editorForm()
      }).then(function(result) {
        if (!result.ok) {
          showToast(result.data.detail || t('No se pudo deshacer'), 'error');
          return;
        }
        showEditorAlert('');
        showLoadedFile(result.data, false);
        afterSaveToast(result.data, t('Se ha deshecho el último guardado'));
      });
    });
  }, { icon: '↩️', confirmLabel: t('Deshacer'), tone: 'accent' });
});

// Ctrl+S (o Cmd+S) guarda el archivo abierto, como en cualquier editor.
document.addEventListener('keydown', function(event) {
  if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 's' && editorIsOpen()
      && topModal() === document.getElementById('editor-modal')) {
    event.preventDefault();
    document.getElementById('modal-save-btn').click();
  }
});

var ta = document.getElementById('config-editor');
var ln = document.getElementById('line-numbers');
enableCodeEditorTab(ta);
enableCodeEditorTab(document.getElementById('props-raw-editor'));

function syncLines() {
  if (!ta || !ln) {
    return;
  }
  var lines = ta.value.split('\n');
  var nums = '';
  for (var i = 1; i <= lines.length; i++) {
    nums += i + '\n';
  }
  ln.textContent = nums;
  ln.scrollTop = ta.scrollTop;
  var lineNum = ta.value.substring(0, ta.selectionStart).split('\n').length;
  document.getElementById('line-info').textContent = t('Línea {n} de {total}', { n: lineNum, total: lines.length });
}

ta.addEventListener('input', syncLines);
ta.addEventListener('click', syncLines);
ta.addEventListener('keyup', syncLines);
ta.addEventListener('scroll', function() { ln.scrollTop = ta.scrollTop; });

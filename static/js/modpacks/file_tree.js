// Árboles de archivos de las pestañas Config de mods y KubeJS. Se pintan
// enteros dentro de la caja con scroll (.mod-tree-body): los grupos salen
// plegados, así que aunque haya cientos de mods no pesa, y paginar además
// del scroll solo obligaba a ir pasando páginas.

// -- Config de mods -----------------------------------------------------------
// Además de config/, la config del mundo activo (serverconfig/, que en Forge
// manda sobre config/) y las plantillas para mundos nuevos (defaultconfigs/)
// salen como grupos propios: claves «@serverconfig» y «@defaultconfigs».
var configRootsInfo = {};
var configTags = {};
var CONFIG_ROOT_KEYS = { '@serverconfig': 'serverconfig', '@defaultconfigs': 'defaultconfigs' };

function loadModConfigs() {
  document.getElementById('mod-tree').innerHTML = loadingHtml();
  apiFetch('/api/modpacks/' + encodeURIComponent(currentModpack) + '/configs')
    .then(function(response) { return response.json(); })
    .then(function(data) {
      modConfigs = Object.assign({}, data.mods);
      configRootsInfo = data.roots || {};
      configTags = data.tags || {};
      Object.keys(CONFIG_ROOT_KEYS).forEach(function(key) {
        var info = configRootsInfo[CONFIG_ROOT_KEYS[key]];
        if (info && info.files.length) {
          modConfigs[key] = info.files;
        }
      });
      filteredModKeys = sortedKeys(modConfigs, activeModFilter || null);
      if (contentSearchActive()) {
        runContentSearch();
      } else {
        renderTree('mod');
      }
    })
    .catch(function() {
      document.getElementById('mod-tree').innerHTML =
        '<p class="empty-msg error-msg pad-m">' + t('No se pudieron cargar los archivos de config. Vuelve a abrir la pestaña para reintentarlo.') + '</p>';
    });
}

function configGroupLabel(key) {
  if (key === '__root__') {
    return t('Raíz de config');
  }
  if (key === '@serverconfig') {
    return t('Config del mundo activo ({path})', { path: configRootsInfo.serverconfig.label });
  }
  if (key === '@defaultconfigs') {
    return t('Plantillas para mundos nuevos (defaultconfigs)');
  }
  return key;
}

document.getElementById('mod-search').addEventListener('input', function() {
  activeModFilter = this.value;
  if (contentSearchActive()) {
    scheduleContentSearch();
    return;
  }
  filteredModKeys = sortedKeys(modConfigs, this.value);
  renderTree('mod');
});

// -- Buscar dentro de los archivos de config ----------------------------------
var contentSearchTimer = null;
var contentSearchSeq = 0;

function contentSearchActive() {
  return document.getElementById('mod-search-content').checked && activeModFilter.trim().length >= 2;
}

document.getElementById('mod-search-content').addEventListener('change', function() {
  if (contentSearchActive()) {
    runContentSearch();
  } else {
    filteredModKeys = sortedKeys(modConfigs, activeModFilter);
    renderTree('mod');
  }
});

function scheduleContentSearch() {
  clearTimeout(contentSearchTimer);
  contentSearchTimer = setTimeout(runContentSearch, 350);
}

function highlightMatch(text, query) {
  var index = text.toLowerCase().indexOf(query.toLowerCase());
  if (index === -1) {
    return escHtml(text);
  }
  return escHtml(text.substring(0, index)) + '<mark class="hl">' + escHtml(text.substring(index, index + query.length))
    + '</mark>' + escHtml(text.substring(index + query.length));
}

function runContentSearch() {
  var query = activeModFilter.trim();
  var tree = document.getElementById('mod-tree');
  var count = document.getElementById('mod-tree-count');
  var seq = ++contentSearchSeq;
  tree.innerHTML = loadingHtml();
  apiJson('/api/modpacks/' + encodeURIComponent(currentModpack) + '/configs/search?q=' + encodeURIComponent(query))
    .then(function(result) {
      if (seq !== contentSearchSeq) {
        return;
      }
      if (!result.ok) {
        tree.innerHTML = '<p class="empty-msg error-msg pad-m">' + escHtml(result.data.detail || t('No se pudo buscar')) + '</p>';
        return;
      }
      var matches = result.data.matches;
      count.style.display = '';
      if (result.data.truncated) {
        count.textContent = t('Más de {n} coincidencias: afina la búsqueda', { n: matches.length });
      } else {
        count.textContent = matches.length === 1 ? t('1 coincidencia') : t('{n} coincidencias', { n: matches.length });
      }
      if (!matches.length) {
        tree.innerHTML = '<p class="empty-msg pad-m">' + t('Sin resultados') + '</p>';
        return;
      }
      var html = '';
      var lastFile = null;
      matches.forEach(function(match) {
        var fileKey = match.root + ':' + match.path;
        if (fileKey !== lastFile) {
          if (lastFile !== null) {
            html += '</div>';
          }
          var prefix = match.root === 'config' ? '' : (configRootsInfo[match.root] ? configRootsInfo[match.root].label : match.root) + '/';
          html += '<div class="cfg-search-file"><div class="cfg-search-path">' + escHtml(prefix + match.path) + '</div>';
          lastFile = fileKey;
        }
        html += '<div class="mod-file-item cfg-search-hit" data-type="cfg" data-root="' + escHtml(match.root) + '"'
          + ' data-path="' + escHtml(match.path) + '" data-line="' + match.line + '">'
          + '<span class="cfg-search-line">' + match.line + '</span>' + highlightMatch(match.text, query) + '</div>';
      });
      tree.innerHTML = html + '</div>';
    });
}


// -- KubeJS -------------------------------------------------------------------
function loadKubejs() {
  var tab = document.getElementById('mtab-kubejs');
  apiFetch('/api/modpacks/' + encodeURIComponent(currentModpack) + '/kubejs')
    .then(function(response) { return response.json(); })
    .then(function(data) {
      if (data.exists) {
        // inline-flex, como el resto de pestañas (.mgmt-tab): con inline-block
        // se perdía el hueco entre el icono y el texto.
        tab.style.display = 'inline-flex';
        kubejsFiles = data.groups;
        filteredKjsKeys = sortedKeys(kubejsFiles, null);
        renderTree('kjs');
        var downloadBtn = document.getElementById('btn-download-kjs');
        downloadBtn.href = '/api/modpacks/' + encodeURIComponent(currentModpack)
          + '/kubejs/download';
        downloadBtn.setAttribute('download', currentModpack + '-kubejs.zip');
      } else {
        tab.style.display = 'none';
      }
    })
    .catch(function() { tab.style.display = 'none'; });
}

document.getElementById('kubejs-search').addEventListener('input', function() {
  activeKjsFilter = this.value;
  filteredKjsKeys = sortedKeys(kubejsFiles, this.value);
  renderTree('kjs');
});


// -- Tree renderer ------------------------------------------------------------
var activeModFilter = '';
var activeKjsFilter = '';

// Orden: la raíz, la config del mundo activo, las plantillas y después los mods.
function treeKeyRank(key) {
  var special = ['__root__', '@serverconfig', '@defaultconfigs'].indexOf(key);
  return special === -1 ? 3 : special;
}

function sortedKeys(data, filter) {
  var keys = Object.keys(data).sort(function(a, b) {
    return treeKeyRank(a) - treeKeyRank(b) || a.localeCompare(b);
  });
  if (filter) {
    var filterLower = filter.toLowerCase();
    keys = keys.filter(function(key) {
      if (treeKeyRank(key) < 3) {
        return data[key].some(function(filename) { return filename.toLowerCase().indexOf(filterLower) !== -1; });
      }
      return key.toLowerCase().indexOf(filterLower) !== -1
        || data[key].some(function(filename) { return filename.toLowerCase().indexOf(filterLower) !== -1; });
    });
  }
  return keys;
}

function getFilteredFiles(files, groupKey, filter) {
  if (!filter) {
    return files;
  }
  var filterLower = filter.toLowerCase();
  if (treeKeyRank(groupKey) === 3 && groupKey.toLowerCase().indexOf(filterLower) !== -1) {
    return files;
  }
  return files.filter(function(filename) { return filename.toLowerCase().indexOf(filterLower) !== -1; });
}

// Texto del pie del árbol: el total, o «X de Y» si hay un filtro puesto.
function treeCountText(shown, total, singular, plural, hasFilter) {
  var noun = total === 1 ? t(singular) : t(plural);
  return hasFilter ? t('{shown} de {total} {noun}', { shown: shown, total: total, noun: noun }) : total + ' ' + noun;
}

// Cuenta los archivos de los grupos dados (solo los que pasan el filtro, si hay).
function countTreeFiles(data, keys, filter, filterFn) {
  return keys.reduce(function(sum, key) {
    return sum + (filter ? filterFn(data[key], key, filter) : data[key]).length;
  }, 0);
}

function renderTree(which) {
  var isKjs = which === 'kjs';
  var keys = isKjs ? filteredKjsKeys : filteredModKeys;
  var data = isKjs ? kubejsFiles : modConfigs;
  var filter = isKjs ? activeKjsFilter : activeModFilter;
  var treeId = isKjs ? 'kubejs-tree' : 'mod-tree';
  var countId = isKjs ? 'kubejs-tree-count' : 'mod-tree-count';
  var itemClass = isKjs ? 'kjs-file-item mod-file-item' : 'cfg-file-item mod-file-item';
  var tree = document.getElementById(treeId);
  var count = document.getElementById(countId);
  var hasFilter = filter.length > 0;
  // Config cuenta mods (la raíz de config/ no es un mod); KubeJS cuenta
  // archivos, porque sus grupos son carpetas y no mods.
  if (isKjs) {
    count.textContent = treeCountText(countTreeFiles(data, keys, filter, getFilteredFiles),
      countTreeFiles(data, Object.keys(data), '', getFilteredFiles), 'archivo', 'archivos', hasFilter);
  } else {
    var notRoot = function(key) { return treeKeyRank(key) === 3; };
    count.textContent = treeCountText(keys.filter(notRoot).length,
      Object.keys(data).filter(notRoot).length, 'mod', 'mods', hasFilter);
  }
  count.style.display = '';
  if (!keys.length) {
    tree.innerHTML = '<p class="empty-msg pad-m">' + t('Sin resultados') + '</p>';
    return;
  }
  var html = '';
  keys.forEach(function(key) {
    var label = isKjs ? (key === '__root__' ? t('Raíz de kubejs') : key) : configGroupLabel(key);
    var root = isKjs ? '' : (CONFIG_ROOT_KEYS[key] || 'config');
    var allFiles = data[key];
    var files = getFilteredFiles(allFiles, key, filter);
    var openClass = hasFilter ? ' open' : '';
    html += '<div class="mod-group">'
      + '<div class="mod-group-header' + openClass + '"><span>' + escHtml(label)
      + ' <span class="text-muted fw-normal">(' + files.length
      + (allFiles.length !== files.length ? '/' + allFiles.length : '') + ')</span></span>'
      + '<svg class="icon mg-arrow" aria-hidden="true"><use href="#i-chevron-right"/></svg></div>'
      + '<div class="mod-file-list' + openClass + '">';
    files.forEach(function(filePath) {
      var fname = filePath.split('/').pop();
      var display = escHtml(fname);
      if (hasFilter) {
        var filterLower = filter.toLowerCase();
        var matchIndex = fname.toLowerCase().indexOf(filterLower);
        if (matchIndex !== -1) {
          display = escHtml(fname.substring(0, matchIndex))
            + '<mark class="hl">'
            + escHtml(fname.substring(matchIndex, matchIndex + filter.length)) + '</mark>'
            + escHtml(fname.substring(matchIndex + filter.length));
        }
      }
      var tags = isKjs ? [] : (configTags[root + ':' + filePath] || []);
      var badges = '';
      if (tags.indexOf('client') !== -1) {
        badges += '<span class="tree-badge" title="' + escHtml(t('Config de cliente: en el servidor no hace nada')) + '">' + t('cliente') + '</span>';
      }
      if (tags.indexOf('overridden') !== -1) {
        badges += '<span class="tree-badge tree-badge-warn" title="' + escHtml(t('El mundo activo tiene su propia copia en serverconfig/, que es la que manda')) + '">' + t('anulado') + '</span>';
      }
      if (tags.indexOf('stub') !== -1) {
        badges += '<span class="tree-badge" title="' + escHtml(t('Solo avisa de que la config se ha movido')) + '">' + t('movido') + '</span>';
      }
      var dim = tags.length > 0;
      html += '<div class="' + itemClass + (dim ? ' is-dim' : '') + '" data-path="' + escHtml(filePath) + '" data-type="' + (isKjs ? 'kjs' : 'cfg') + '"'
        + (isKjs ? '' : ' data-root="' + root + '"') + '>'
        + '<span class="tree-file-name">' + display + '</span>' + badges + '</div>';
    });
    html += '</div></div>';
  });
  tree.innerHTML = html;
  tree.querySelectorAll('.mod-group-header').forEach(function(header) {
    header.addEventListener('click', function() {
      this.classList.toggle('open');
      this.nextElementSibling.classList.toggle('open');
    });
  });
}

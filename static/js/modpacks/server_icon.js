// Carátula del modpack (routes/app/system.py → /api/modpacks/{name}/icon).
//
// Se guarda como server-icon.png, que es a la vez el logo del panel y el
// icono de la lista de servidores de Minecraft. Minecraft solo lo acepta en
// PNG de 64×64 exactos, así que el recorte y la reducción se hacen aquí con
// un canvas (sin librerías de imágenes en el servidor) y se sube ya listo.
var serverIconModal = document.getElementById('server-icon-modal');
var serverIconCanvas = document.getElementById('server-icon-canvas');
var serverIconMini = document.getElementById('server-icon-mini');
var serverIconSave = document.getElementById('server-icon-save');
var serverIconRemove = document.getElementById('server-icon-remove');
var SERVER_ICON_SIZE = 64;
var serverIconSource = null; // la imagen elegida (Image), o null si aún no hay
var serverIconFit = 'cover';
var serverIconPack = null;

function serverIconBusy() {
  return serverIconSave.classList.contains('is-busy') || serverIconRemove.classList.contains('is-busy');
}

function closeServerIconModal() {
  if (!serverIconBusy()) {
    serverIconModal.classList.remove('show');
  }
}

function clearServerIconCanvas() {
  [serverIconCanvas, serverIconMini].forEach(function(canvas) {
    canvas.getContext('2d').clearRect(0, 0, canvas.width, canvas.height);
  });
}

// Pinta img en 64×64. «Recortar» llena el cuadro cortando lo que sobra por
// los lados; «Entera» la mete completa y deja transparente el resto. Las
// imágenes pequeñas (pixel art de 16 o 32 px) se amplían sin suavizar para
// que no salgan borrosas.
function drawServerIcon(img, fit) {
  var w = img.naturalWidth || img.width;
  var h = img.naturalHeight || img.height;
  if (!w || !h) {
    return;
  }
  var scale = fit === 'contain' ? Math.min(SERVER_ICON_SIZE / w, SERVER_ICON_SIZE / h)
    : Math.max(SERVER_ICON_SIZE / w, SERVER_ICON_SIZE / h);
  var dw = w * scale;
  var dh = h * scale;
  var ctx = serverIconCanvas.getContext('2d');
  ctx.clearRect(0, 0, SERVER_ICON_SIZE, SERVER_ICON_SIZE);
  ctx.imageSmoothingEnabled = scale < 1;
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(img, (SERVER_ICON_SIZE - dw) / 2, (SERVER_ICON_SIZE - dh) / 2, dw, dh);
  var mini = serverIconMini.getContext('2d');
  mini.clearRect(0, 0, SERVER_ICON_SIZE, SERVER_ICON_SIZE);
  mini.drawImage(serverIconCanvas, 0, 0);
}

function loadServerIconImage(src, onLoad, onError) {
  var img = new Image();
  img.onload = function() { onLoad(img); };
  img.onerror = onError || function() {};
  img.src = src;
}

function chooseServerIconFile(file) {
  if (!file) {
    return;
  }
  if (!/^image\//.test(file.type)) {
    showToast(t('Elige una imagen (PNG, JPG, GIF o WebP)'), 'error');
    return;
  }
  var url = URL.createObjectURL(file);
  loadServerIconImage(url, function(img) {
    URL.revokeObjectURL(url);
    serverIconSource = img;
    drawServerIcon(img, serverIconFit);
    serverIconSave.disabled = false;
  }, function() {
    URL.revokeObjectURL(url);
    showToast(t('No se pudo abrir la imagen'), 'error');
  });
}

function setServerIconFit(fit) {
  serverIconFit = fit;
  document.querySelectorAll('#server-icon-fit .segmented-btn').forEach(function(btn) {
    var active = btn.dataset.fit === fit;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
  if (serverIconSource) {
    drawServerIcon(serverIconSource, fit);
  }
}

// Tras guardar o quitar: la lista y la cabecera piden el logo con su nueva
// fecha (?v=), así que se ve el cambio al momento.
function applyServerIconState(name, state) {
  if (modpackInfo[name]) {
    modpackInfo[name].has_icon = state.has_icon;
    modpackInfo[name].icon_version = state.icon_version;
    modpackInfo[name].custom_icon = state.custom_icon;
  }
  if (currentModpack === name) {
    renderMgmtHeader(name);
  }
  loadModpacks();
}

document.getElementById('btn-server-icon').addEventListener('click', function() {
  if (!currentModpack) {
    return;
  }
  serverIconPack = currentModpack;
  var pack = modpackInfo[serverIconPack] || { name: serverIconPack };
  serverIconSource = null;
  serverIconSave.disabled = true;
  document.getElementById('server-icon-file').value = '';
  document.getElementById('server-icon-name').textContent = serverIconPack;
  serverIconRemove.hidden = !pack.custom_icon;
  setServerIconFit('cover');
  clearServerIconCanvas();
  // Mientras no se elija otra, se enseña la que tiene ahora.
  if (pack.has_icon) {
    loadServerIconImage('/api/modpacks/' + encodeURIComponent(serverIconPack) + '/icon'
      + (pack.icon_version ? '?v=' + encodeURIComponent(pack.icon_version) : ''), function(img) {
      if (!serverIconSource) {
        drawServerIcon(img, 'cover');
      }
    });
  }
  serverIconModal.classList.add('show');
});

document.getElementById('server-icon-file').addEventListener('change', function(event) {
  chooseServerIconFile(event.target.files[0]);
});

var serverIconDrop = document.getElementById('server-icon-drop');
serverIconDrop.addEventListener('dragover', function(event) {
  event.preventDefault();
  serverIconDrop.classList.add('drag-over');
});
serverIconDrop.addEventListener('dragleave', function() {
  serverIconDrop.classList.remove('drag-over');
});
serverIconDrop.addEventListener('drop', function(event) {
  event.preventDefault();
  serverIconDrop.classList.remove('drag-over');
  chooseServerIconFile(event.dataTransfer.files[0]);
});

document.querySelectorAll('#server-icon-fit .segmented-btn').forEach(function(btn) {
  btn.addEventListener('click', function() { setServerIconFit(btn.dataset.fit); });
});

serverIconSave.addEventListener('click', function() {
  if (!serverIconSource || serverIconBusy()) {
    return;
  }
  var name = serverIconPack;
  setBusy(serverIconSave, true);
  serverIconCanvas.toBlob(function(blob) {
    if (!blob) {
      setBusy(serverIconSave, false);
      showToast(t('No se pudo preparar la imagen'), 'error');
      return;
    }
    var form = new FormData();
    form.append('file', blob, 'server-icon.png');
    apiJson('/api/modpacks/' + encodeURIComponent(name) + '/icon', { method: 'POST', body: form }).then(function(result) {
      setBusy(serverIconSave, false);
      if (!result.ok) {
        showToast(result.data.detail || t('No se pudo guardar la carátula'), 'error');
        return;
      }
      serverIconModal.classList.remove('show');
      showToast(t('Carátula guardada. En Minecraft se verá la próxima vez que inicies el servidor.'), 'success');
      applyServerIconState(name, result.data);
    });
  }, 'image/png');
});

serverIconRemove.addEventListener('click', function() {
  if (serverIconBusy()) {
    return;
  }
  var name = serverIconPack;
  setBusy(serverIconRemove, true);
  apiJson('/api/modpacks/' + encodeURIComponent(name) + '/icon', { method: 'DELETE' }).then(function(result) {
    setBusy(serverIconRemove, false);
    if (!result.ok) {
      showToast(result.data.detail || t('No se pudo quitar la carátula'), 'error');
      return;
    }
    serverIconModal.classList.remove('show');
    showToast(t('Carátula propia quitada'), 'success');
    applyServerIconState(name, result.data);
  });
});

document.getElementById('server-icon-close').addEventListener('click', closeServerIconModal);
document.getElementById('server-icon-cancel').addEventListener('click', closeServerIconModal);
serverIconModal.addEventListener('click', function(event) {
  if (event.target === serverIconModal) {
    closeServerIconModal();
  }
});

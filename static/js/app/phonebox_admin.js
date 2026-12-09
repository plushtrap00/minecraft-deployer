// -- Configuración → Móvil (solo admin): panel en el móvil con PhoneBox -------
// Todo opcional. Se guarda en el .env, pero services/app/phonebox.py lo lee en
// cada vuelta: guardar aquí se aplica al momento. La clave de webhooks y la
// de encender/parar son de solo escritura, como los demás secretos.

function loadPhoneBoxConfig() {
  var status = document.getElementById('phonebox-status');
  apiJson('/api/admin/phonebox').then(function(result) {
    if (!result.ok) {
      status.innerHTML = noticeHtml('error', t('No se pudo leer la configuración de PhoneBox.'));
      return;
    }
    var data = result.data;
    var secretsSet = data.secrets_set || {};
    document.getElementById('phonebox-url').value = data.url || '';
    document.getElementById('phonebox-fingerprint').value = data.fingerprint || '';
    setSecretField('phonebox-token', !!secretsSet.token);
    setSecretField('phonebox-action-key', !!secretsSet.action_key);
    document.getElementById('phonebox-action-key').type = 'password';
    renderPhoneBoxStatus(data);
  });
}

function renderPhoneBoxStatus(data) {
  var status = document.getElementById('phonebox-status');
  var last = data.status || {};
  var actions = (data.secrets_set || {}).action_key
    ? t('Encender y parar desde el móvil: activado.')
    : t('Encender y parar desde el móvil: desactivado (sin clave).');
  if (!data.sending) {
    status.innerHTML = noticeHtml('info', t('El estado no se manda al móvil: falta la dirección, la huella o la clave de webhooks.') + ' ' + actions);
  } else if (last.ok === true) {
    status.innerHTML = noticeHtml('ok', t('Mandando el estado al móvil: el último envío llegó bien.') + ' ' + actions);
  } else if (last.ok === false) {
    status.innerHTML = noticeHtml('error', t('El último envío a PhoneBox falló: {error}', { error: escHtml(t(last.error || '')) }) + ' ' + actions);
  } else {
    status.innerHTML = noticeHtml('info', t('Configurado; el primer envío sale en unos segundos.') + ' ' + actions);
  }
}

function phoneBoxFormValues() {
  return {
    url: document.getElementById('phonebox-url').value.trim(),
    fingerprint: document.getElementById('phonebox-fingerprint').value.trim(),
    token: document.getElementById('phonebox-token').value.trim(),
    action_key: document.getElementById('phonebox-action-key').value.trim(),
    clear: secretsToClear(document.getElementById('cfg-content-phonebox'))
  };
}

function postPhoneBox(url, body) {
  return apiJson(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body)
  });
}

// Una clave nueva al azar (24 bytes, base64url): se ve en claro para copiarla al PC.
function newPhoneBoxActionKey() {
  var bytes = new Uint8Array(24);
  crypto.getRandomValues(bytes);
  var text = '';
  for (var i = 0; i < bytes.length; i++) {
    text += String.fromCharCode(bytes[i]);
  }
  return btoa(text).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

document.getElementById('phonebox-token-vis').addEventListener('click', function() {
  var input = document.getElementById('phonebox-token');
  input.type = input.type === 'password' ? 'text' : 'password';
  this.innerHTML = icon(input.type === 'password' ? 'eye' : 'eye-off');
});

document.getElementById('phonebox-generate-btn').addEventListener('click', function() {
  var input = document.getElementById('phonebox-action-key');
  input.value = newPhoneBoxActionKey();
  input.type = 'text';
  delete input.dataset.clear;
  input.focus();
  input.select();
  showToast(t('Clave nueva: cópiala al PC y pulsa Guardar.'), 'success');
});

document.getElementById('phonebox-fingerprint-btn').addEventListener('click', function() {
  var btn = this;
  var url = document.getElementById('phonebox-url').value.trim();
  if (!url) {
    showToast(t('Escribe primero la dirección de PhoneBox'), 'error');
    return;
  }
  var hint = document.getElementById('phonebox-fingerprint-hint');
  btn.disabled = true;
  postPhoneBox('/api/admin/phonebox/fingerprint', { url: url }).then(function(result) {
    btn.disabled = false;
    if (!result.ok) {
      showToast(result.data.detail || t('No se pudo leer la huella'), 'error');
      return;
    }
    document.getElementById('phonebox-fingerprint').value = result.data.fingerprint;
    hint.textContent = t('Leída del PC. Comprueba que empieza igual que la que enseña PhoneBox ({start}…) antes de guardar.', {
      start: result.data.fingerprint.slice(0, 8).toUpperCase().replace(/(..)(?=.)/g, '$1:')
    });
  });
});

document.getElementById('phonebox-test-btn').addEventListener('click', function() {
  var btn = this;
  btn.disabled = true;
  postPhoneBox('/api/admin/phonebox/test', phoneBoxFormValues()).then(function(result) {
    btn.disabled = false;
    if (result.ok) {
      showToast(t('Estado enviado. Mira el móvil.'), 'success');
    } else {
      showToast(result.data.detail || t('No se pudo enviar la prueba'), 'error');
    }
  });
});

document.getElementById('phonebox-save-btn').addEventListener('click', function() {
  var btn = this;
  busyWhile(btn, function() {
    return postPhoneBox('/api/admin/phonebox', phoneBoxFormValues()).then(function(result) {
      if (result.ok) {
        showToast(t('Configuración de PhoneBox guardada'), 'success');
        flashDone(btn);
        // El hilo manda enseguida (se le despierta al guardar): el estado, un poco después.
        loadPhoneBoxConfig();
        setTimeout(loadPhoneBoxConfig, 3000);
      } else {
        showToast(result.data.detail || t('No se pudo guardar la configuración de PhoneBox'), 'error');
      }
    });
  });
});

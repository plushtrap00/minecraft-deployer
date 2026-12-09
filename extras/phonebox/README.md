# El servidor en un panel PhoneBox

[PhoneBox](https://github.com/ersinkoc/phonebox) convierte un móvil viejo en un panel de escritorio conectado a tu PC.
Con esto, una página de PhoneBox muestra el servidor de Minecraft:

- **En marcha**: el modpack, TPS, RAM, los jugadores conectados y las últimas 40 líneas de la consola, con un botón
  **Parar** (dos toques).
- **Parado**: la lista de servidores instalados; tocas uno (dos veces) y arranca.

Es solo para mirar y encender/parar: desde el móvil no se pueden mandar comandos ni tocar nada más.

## Cómo funciona

```
Deployer ──(cada 2 s, HTTPS con la huella del certificado comprobada)──▶ PhoneBox en el PC ──▶ móvil
móvil ──(atajo de PhoneBox)──▶ PC: deployer-phonebox.ps1 ──(red local, clave propia)──▶ Deployer /api/phonebox/*
```

- El Deployer manda un único valor `mc` al puerto Wi-Fi de webhooks de PhoneBox (`services/app/phonebox.py`). Si la
  huella del certificado no es la configurada, no manda nada.
- Encender y parar usan `/api/phonebox/start` y `/api/phonebox/stop` (`routes/app/phonebox.py`), que no usan la sesión
  del panel sino `PHONEBOX_ACTION_KEY`, y además solo aceptan peticiones directas desde la red local o Tailscale: nunca
  a través del túnel de Cloudflare ni de otro proxy, aunque lleven la clave. Sin `PHONEBOX_ACTION_KEY` esas rutas no
  existen. Quedan en el registro de actividad como el usuario «PhoneBox».
- La EULA nunca se acepta desde aquí, ni se fuerza el arranque con mods pendientes: el widget enseña el motivo y se
  hace desde el panel.

## Configurar

### 1. En el servidor (`.env` del Deployer)

```ini
PHONEBOX_URL=https://192.168.1.36:8766            # IP del PC y puerto de Wi-Fi & Tailscale de PhoneBox
PHONEBOX_FINGERPRINT=<huella SHA-256>             # PhoneBox › Ajustes › Wi-Fi & Tailscale
PHONEBOX_TOKEN=<clave de webhooks>                # PhoneBox › Ajustes › Webhooks (no la del móvil)
PHONEBOX_ACTION_KEY=<clave nueva>                 # python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Se lee del `.env` en cada vuelta: los cambios se aplican al momento, sin reiniciar el panel.

### 2. En el PC con Windows

1. Copia `deployer-phonebox.ps1` a `%APPDATA%\PhoneBox\`.
2. Guarda la misma `PHONEBOX_ACTION_KEY` en `%APPDATA%\PhoneBox\deployer-phonebox.key` (una línea, nada más).
3. Si el Deployer no está en `http://192.168.1.100:8000`, cambia `$Deployer` al principio del script.
4. En PhoneBox › Ajustes › Atajos, crea dos atajos:

| Id | Programa | Argumentos | Número |
|---|---|---|---|
| `mc-start` | `powershell.exe` | `-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File C:\Users\<tú>\AppData\Roaming\PhoneBox\deployer-phonebox.ps1 -Action start -Index {value}` | de 0 a 49, de 1 en 1 |
| `mc-stop` | `powershell.exe` | `-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File C:\Users\<tú>\AppData\Roaming\PhoneBox\deployer-phonebox.ps1 -Action stop` | — |

### 3. El widget

Añade un widget **HTML personalizado** a una página (12 × 6 para que quepa la consola) y pega `widget.html` entero en
su campo HTML.

## Si algo no va

- **«Sin datos del Deployer»**: mira el log del panel (`journalctl -u minecraft-deployer`): sale
  `📱 PhoneBox: no se ha podido mandar el estado (…)` con el motivo (huella, clave, PC apagado…).
- **No arranca al tocar**: `%APPDATA%\PhoneBox\deployer-phonebox.log` guarda el error de cada intento fallido.
- La clave viaja por HTTP dentro de tu red local: no la reutilices para nada más.

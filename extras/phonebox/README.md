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

### 1. En el Deployer

Lo más fácil: en el panel, **Configuración → Móvil**. Escribe la dirección de PhoneBox, pulsa **Leer del PC** para
rellenar la huella (y compárala con la que enseña PhoneBox), pega la clave de webhooks y, si quieres encender y parar
desde el móvil, pulsa **Generar** y copia esa clave. **Enviar prueba** manda el estado una vez para comprobarlo todo.
Los instaladores (`install.sh` y `setup.py`) también lo preguntan, y se puede dejar en blanco.

Por debajo se guarda en el `.env`, así que también se puede poner a mano:

```ini
PHONEBOX_URL=https://192.168.1.36:8766            # IP del PC y puerto de Wi-Fi & Tailscale de PhoneBox
PHONEBOX_FINGERPRINT=<huella SHA-256>             # PhoneBox › Ajustes › Wi-Fi & Tailscale
PHONEBOX_TOKEN=<clave de webhooks>                # PhoneBox › Ajustes › Webhooks (no la del móvil)
PHONEBOX_ACTION_KEY=<clave nueva>                 # python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

Se lee del `.env` en cada vuelta: los cambios se aplican al momento, sin reiniciar el panel.

Si no puedes usar **Leer del PC**, la huella también se saca desde el servidor (vale con o sin los `:`):

```sh
openssl s_client -connect 192.168.1.36:8766 </dev/null 2>/dev/null | openssl x509 -noout -fingerprint -sha256
```

Hazlo con el PC y el servidor en tu red de casa, no en una ajena: esa huella es lo que impide que otro equipo se haga
pasar por PhoneBox.

### 2. En el PC con Windows

1. Copia `deployer-phonebox.ps1` a `%APPDATA%\PhoneBox\`.
2. Guarda la misma `PHONEBOX_ACTION_KEY` en `%APPDATA%\PhoneBox\deployer-phonebox.key` (una línea, nada más).
3. Guarda la dirección del Deployer en tu red local en `%APPDATA%\PhoneBox\deployer-phonebox.url`, p. ej.
   `http://192.168.1.50:8000` (la IP del servidor y el puerto del panel; no la dirección del túnel de Cloudflare,
   que se rechaza).
4. En PhoneBox › Ajustes › Atajos, crea dos atajos:

| Id | Programa | Argumentos | Número |
|---|---|---|---|
| `mc-start` | `powershell.exe` | `-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File C:\Users\<tú>\AppData\Roaming\PhoneBox\deployer-phonebox.ps1 -Action start -Index {value}` | de 0 a 49, de 1 en 1 |
| `mc-stop` | `powershell.exe` | `-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File C:\Users\<tú>\AppData\Roaming\PhoneBox\deployer-phonebox.ps1 -Action stop` | — |

### 3. El widget

Añade un widget **HTML personalizado** a una página (12 × 6 para que quepa la consola) y pega `widget.html` entero en
su campo HTML.

Los colores son los de uno de los temas del panel (Amatista, Superficie, Nether o End). Se eligen en
**Apariencia → PhoneBox** (solo admin, y solo aparece con PhoneBox configurado). Valen para toda la instalación y
el widget los cambia solo en unos segundos, sin volver a pegarlo. Si el widget es bajito, los servidores salen en
fichas compactas.

## Si algo no va

- **«Sin datos del Deployer»**: mira el log del panel (`journalctl -u minecraft-deployer`): sale
  `📱 PhoneBox: no se ha podido mandar el estado (…)` con el motivo (huella, clave, PC apagado…).
- **No arranca al tocar**: `%APPDATA%\PhoneBox\deployer-phonebox.log` guarda el error de cada intento fallido.
- La clave viaja por HTTP dentro de tu red local: no la reutilices para nada más.

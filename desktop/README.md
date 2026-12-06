# GS Dot · escritorio (Electron)

El panel de GS Dot como ventana flotante sobre cualquier aplicación, igual que Gentle Dot: pulsas
`Control+Alt+Space` (o el icono de la bandeja) y aparece la transcripción y la traducción encima de lo que estés
haciendo, con ▶ / ❚❚ / ■ dentro.

El panel **es la misma interfaz web** que ya sirve el daemon: la ventana carga `http://127.0.0.1:<puerto>/?shell=desktop`,
así que no hay UI duplicada. Este directorio sólo aporta el caparazón: ventana, atajo, bandeja, permisos de audio y el
arranque del daemon.

```
desktop/
├── main.js             proceso principal: ventana, tray, atajo, permisos, IPC
├── preload.js          contrato window.gsDot (contextBridge)
├── lib/daemon.js       attach o spawn del daemon del host + /health
├── lib/system-audio.js fuente virtual de audio del sistema (PipeWire)
├── lib/store.js        settings.json y window-state.json
├── lib/icon.js         icono del tray (PNG embebido, sin red)
└── lib/selftest.js     `GS_DOT_SELFTEST=1`: comprueba todo y escribe un informe
```

## Requisitos

- Node 22+ y npm.
- El repo con su venv (`.venv/bin/python`) y las dependencias del backend instaladas:
  `python3 -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt`.
- Linux (probado en Ubuntu 24.04, GNOME, X11, PipeWire) o cualquier plataforma con Electron.

## Instalar y ejecutar

```sh
cd desktop
npm install
npm start
```

`npm install` sólo trae Electron; el binario (~100 MB) se descarga la primera vez que arrancas, así que el primer
`npm start` tarda un poco más.

Al arrancar, la app queda **oculta**: se abre con el atajo o desde la bandeja.

| | |
| :-- | :-- |
| Atajo global | `Control+Alt+Space` → muestra / oculta el panel (al mostrarlo, toma el foco) |
| Bandeja | Mostrar/Ocultar panel · Abrir en el navegador · Salir |
| Panel | Sin marco, siempre encima (nivel `screen-saver`, visible en todos los escritorios y sobre pantalla completa), redimensionable, sin entrada en la barra de tareas |
| Memoria | Posición y tamaño en `window-state.json`; se ignoran si quedan fuera de todas las pantallas |
| Salir | Cierra la ventana a la bandeja; `Salir` (bandeja o `window.gsDot.quit()`) termina la app y el daemon si lo arrancó ella |

### Atajo configurable

No hay UI para esto: se edita `settings.json` en la carpeta de datos de la app
(`${XDG_CONFIG_HOME:-~/.config}/gs-dot-desktop/settings.json`):

```json
{ "shortcut": "Control+Alt+Space" }
```

Cualquier acelerador de Electron vale (`Super+Shift+D`, `Control+Alt+T`, …). Se aplica al arrancar. Si el atajo está
ocupado por otra aplicación, la app intenta el valor por defecto y, si tampoco, avisa por consola y deja sólo la
bandeja. El archivo se crea con el valor por defecto la primera vez.

## Daemon

Al arrancar, la app:

1. Mira si algo escucha en `127.0.0.1:${GS_DOT_PORT:-4318}`. Si sí, **espera** a que `/health` responda (puede ser un
   daemon que todavía está arrancando) y nunca levanta un segundo daemon en ese puerto.
2. Si el puerto está libre, **arranca** `<repo>/.venv/bin/python -m app.main` con `cwd <repo>/backend`
   (`<repo>` se resuelve subiendo un nivel desde `desktop/`; el intérprete se puede cambiar con `GS_DOT_PYTHON`).
3. Espera a `/health` hasta **60 s**. Si el proceso muere (código o señal) o no responde, muestra un diálogo con el
   error y la ruta del log, y sale.
4. **Verifica quién escucha en el puerto** antes de cargar la página, porque esa página recibe permiso de micrófono y
   pantalla. En Linux mira el dueño del socket en `/proc`: tiene que ser el hijo que arrancó la app, o un daemon de **tu
   usuario** cuyo `cwd` sea `<repo>/backend` y que corra `app.main`. Cualquier otro proceso (otro servicio, otro usuario,
   o el contenedor de Docker, que escucha vía `docker-proxy` de root) se **rechaza** con un error. En otras plataformas
   sólo acepta el daemon que arrancó ella.
5. **Sólo mata el daemon que arrancó él** (también si se cierra mientras arranca), en `before-quit`: `SIGTERM`, y
   `SIGKILL` si sigue vivo 5 s después. Un daemon que ya estaba corriendo (por ejemplo
   `cd backend && ../.venv/bin/python -m app.main`) sigue vivo.

La salida del daemon (stdout y stderr, con prefijo `[out]` / `[err]`) se escribe en:

```
${XDG_CONFIG_HOME:-~/.config}/gs-dot-desktop/logs/daemon.log
```

Dónde vive todo lo de la app:

```
~/.config/gs-dot-desktop/
├── settings.json        atajo global
├── window-state.json    posición/tamaño del panel
└── logs/daemon.log      salida del daemon cuando lo arranca la app
```

## Permisos y seguridad

- `nodeIntegration: false`, `contextIsolation: true`, `sandbox: true` en el renderer.
- `setPermissionRequestHandler` / `setPermissionCheckHandler`: se concede **sólo** `media` y `display-capture`, y **sólo**
  al origen del daemon (`http://127.0.0.1:<puerto>`). Todo lo demás se deniega.
- `getDisplayMedia` no abre selector: `setDisplayMediaRequestHandler` devuelve la pantalla principal (el audio de la
  pestaña/pantalla se explica abajo).

## Contrato del preload

`preload.js` expone exactamente esto en el mundo del renderer:

```js
window.gsDot = {
  platform: 'linux',   // process.platform: 'linux' | 'darwin' | 'win32'
  hide(): void,        // oculta el panel; se reabre con el atajo o la bandeja
  quit(): void,        // cierra la app (y el daemon, si lo arrancó ella)
};
```

Ejemplo para la UI web (un botón «ocultar panel»):

```js
document.querySelector('#btn-hide')?.addEventListener('click', () => window.gsDot?.hide());
```

Notas:

- En un navegador `window.gsDot` no existe: úsalo con `window.gsDot?.…` (y `?shell=desktop` para distinguir el shell).
- Los IPC (`gs-dot:hide`, `gs-dot:quit`) se aceptan sólo si vienen del origen del daemon.
- `platform` está pensado justamente para que la UI decida cómo capturar audio (ver abajo).

## Audio del sistema en Linux: qué funciona y qué no

Probado en esta máquina (Ubuntu 24.04, GNOME, X11, PipeWire 1.0.5 + pipewire-pulse, Electron 45.6.1 / Chromium 156):

| Opción | Resultado |
| :-- | :-- |
| (a) `setDisplayMediaRequestHandler` con `audio: 'loopback'` | ❌ No. La documentación de Electron 45 dice que `Streams.audio: 'loopback'` «is currently only supported on Windows». Con el handler devolviendo sólo vídeo, `getDisplayMedia({video:true,audio:true})` da **1 pista de vídeo y 0 de audio** (medido en el selftest). |
| (b) Fuentes *monitor* de PulseAudio/PipeWire como dispositivo de entrada | ❌ No directamente. Este Chromium no las lista: `enumerateDevices()` sólo devuelve `Default` y `Built-in Audio Analog Stereo`. |
| (c) Fuente virtual de PipeWire creada por el shell | ✅ Sí. Es lo que hace `lib/system-audio.js`. |

### Lo que hace el shell (opción c)

Al arrancar, en Linux, `lib/system-audio.js` crea una **fuente virtual de PipeWire** que copia el *monitor* del sink por
defecto, con `pw-loopback`:

```sh
pw-loopback -n gs-dot-system-audio -m '[FL, FR]' -C <sink-por-defecto> \
  --capture-props 'stream.capture.sink=true' \
  --playback-props 'media.class=Audio/Source node.description="GS Dot system audio"'
```

Eso añade un micrófono más, llamado **“GS Dot system audio”**, que en realidad es la salida del sistema. Chromium lo
lista como un dispositivo de entrada normal y se puede capturar con `getUserMedia`, es decir, entra por el mismo camino
que el micrófono y no necesita vídeo ni selector de pantalla. Evidencia del selftest:

- `navigator.mediaDevices.enumerateDevices()` → `['Default', 'Built-in Audio Analog Stereo', 'GS Dot system audio']`.
- `getUserMedia({audio:{deviceId:{exact:<ese id>}}})` → 1 pista de audio.
- Con un tono de 440 Hz sonando en la salida del sistema (`pw-play --volume 0.01`): RMS ≈ **0.0104**, pico ≈ **0.0313**
  medidos en el renderer. Sin audio sonando: RMS 0 (silencio, como debe ser).

La fuente existe sólo mientras la app está abierta (muere con el proceso `pw-loopback`; no toca el dispositivo de entrada
por defecto). Se puede desactivar con `GS_DOT_NO_SYSTEM_AUDIO=1`. Si falta `pw-loopback` o PipeWire no responde, la app
lo dice por consola y sigue funcionando con micrófono y con el vídeo de `getDisplayMedia`.

### Lo que la UI web tiene que cambiar para usarlo

En `web/app.js` (`openStream`), para la fuente «Pestaña o sistema» dentro del shell de escritorio:

1. Si `window.gsDot?.platform === 'linux'`, **no** pidas audio por `getDisplayMedia` (en Linux no llega nunca). Pide sólo
   vídeo si lo necesitas, o ni eso.
2. Enumera dispositivos y busca la fuente del shell:
   ```js
   const devices = await navigator.mediaDevices.enumerateDevices();
   const system = devices.find((d) => d.kind === 'audioinput' && /gs dot system audio/i.test(d.label));
   const stream = system
     ? await navigator.mediaDevices.getUserMedia({ audio: { deviceId: { exact: system.deviceId } } })
     : await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true }); // navegador normal
   ```
3. Mejor aún: un desplegable de dispositivos de entrada que incluya esa fuente (y el micrófono), porque así el usuario ve
   qué está escuchando. Los `label` sólo aparecen con permiso de micrófono concedido, que el shell ya da.
4. Opcional: un botón «ocultar panel» usando `window.gsDot.hide()`.

Mientras eso no exista, dentro del escritorio la opción «Pestaña o sistema» falla con «No se compartió audio» (no hay
pista de audio) y hay que usar «Micrófono».

### Windows / macOS

En Windows sí está el loopback de Electron: `GS_DOT_LOOPBACK=1` fuerza `audio: 'loopback'` en el handler de
`getDisplayMedia` (por defecto sólo se usa en Windows). En macOS el audio del sistema depende de ScreenCaptureKit y no
está verificado aquí.

## Variables de entorno

| Variable | Por defecto | Qué hace |
| :-- | :-- | :-- |
| `GS_DOT_PORT` | `4318` | Puerto del daemon al que se conecta o que arranca |
| `GS_DOT_PYTHON` | `<repo>/.venv/bin/python` | Intérprete con el que se arranca el daemon |
| `GS_DOT_SELFTEST` | — | `1`: comprueba todo, escribe `/tmp/gs-dot-selftest.json` + `.png` y sale |
| `GS_DOT_NO_SYSTEM_AUDIO` | — | `1`: no crea la fuente virtual de PipeWire |
| `GS_DOT_LOOPBACK` | — | `1`: fuerza `audio: 'loopback'` en `getDisplayMedia` |
| `GS_DOT_TRANSPARENT` | — | `1`: ventana con fondo transparente (necesita compositor) |

## Selftest

```sh
cd desktop
GS_DOT_SELFTEST=1 npm start          # también: npm run selftest
```

Comprueba que el daemon responde `/health`, que el panel cargó la página del daemon (`did-finish-load` con la URL), que
el atajo global está registrado (`globalShortcut.isRegistered`), que `window.gsDot` existe y que `hide()` cruza el IPC, y
enumera y prueba los dispositivos de audio (micrófono, `getDisplayMedia` y la fuente del sistema). Escribe
`/tmp/gs-dot-selftest.json` y una captura del panel en `/tmp/gs-dot-selftest.png` (la ruta exacta se imprime por consola;
`os.tmpdir()` puede apuntar a un directorio temporal privado), y termina con código 0 si todo está bien.

> Nota: `pw-loopback` sale inmediatamente si se le cierra la entrada estándar, por eso el shell lo lanza con
> `stdio: ['pipe', …]`.

## Limitaciones conocidas

- El panel es la UI web del daemon: si el daemon no está, el panel no tiene nada que mostrar (la app avisa y sale si no
  puede arrancarlo).
- `getDisplayMedia` en el shell siempre comparte **la pantalla principal**; no hay selector de ventana.
- Audio del sistema: en Linux sólo a través de la fuente virtual (ver arriba); en Windows con loopback; en macOS sin
  verificar.
- COOP/COEP, CORS y demás no se tocan: el panel habla con el daemon por su origen normal (`127.0.0.1`).
- No hay empaquetado (`.deb`, `.AppImage`, instalador): es una app de desarrollo (`npm start`).

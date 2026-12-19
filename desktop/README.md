# GS Dot · escritorio (Electron)

El panel de GS Dot como ventana flotante sobre cualquier aplicación, igual que Gentle Dot: pulsas
`Control+Alt+Space` (o el icono de la bandeja) y aparece la transcripción y la traducción encima de lo que estés
haciendo, con ▶ / ❚❚ / ■ dentro.

El panel **es la misma interfaz web** que ya sirve el daemon: la ventana carga
`http://127.0.0.1:<puerto>/?shell=desktop#token=<clave>`, así que no hay UI duplicada. Este directorio sólo aporta el
caparazón: ventana, atajo, bandeja, permisos de audio y el arranque del daemon.

```
desktop/
├── main.js             proceso principal: ventana, tray, atajo, permisos, IPC
├── preload.js          contrato window.gsDot (contextBridge)
├── lib/daemon.js       attach o spawn del daemon + /health + prueba de la clave
├── lib/auth.js         clave de acceso: leer el archivo y pedir la prueba HMAC al servidor
├── lib/permissions.js  qué permiso se concede y a quién (sólo audio, sólo el daemon)
├── lib/system-audio.js fuente virtual de audio del sistema (PipeWire, Linux)
├── lib/display-media.js política de audio del sistema por plataforma (macOS/Windows/Linux)
├── lib/store.js        settings.json y window-state.json
├── assets/             iconos de la app (gs-transcriptor.png 256, SVG, 512/128, tray.png 44 px)
├── lib/icon.js         carga los iconos de assets/ (tray a 22 px; punto rosa de reserva)
├── lib/selftest.js     `GS_DOT_SELFTEST=1`: comprueba todo y escribe un informe
└── test/               node --test: clave/prueba HMAC y política de permisos
```

## Requisitos

- Node 22+ y npm.
- El repo con su venv (`.venv/bin/python`) y las dependencias del backend instaladas:
  `python3 -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt`.
- Linux (probado en Ubuntu 24.04, GNOME, X11, PipeWire) o macOS 13+ con Electron. En macOS el audio del sistema
  necesita macOS 13 Ventura o posterior; ver «Audio del sistema en macOS».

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
| Al arrancar | el panel se muestra apenas carga; `GS_DOT_START_HIDDEN=1` lo deja oculto hasta usar el atajo o la bandeja |
| Atajo global | `Control+Alt+Space` → muestra / oculta el panel (al mostrarlo, toma el foco) |
| Botón ⌄ del panel | minimiza el panel al dock: aparece en la barra de tareas mientras está minimizado y un clic en ese ícono lo vuelve a abrir (al restaurarse sale del dock otra vez) |
| Bandeja | Mostrar/Ocultar panel · Salir |
| Panel | Sin marco, siempre encima (nivel `screen-saver`, visible en todos los escritorios y sobre pantalla completa), redimensionable, sin entrada en la barra de tareas |
| Memoria | Posición y tamaño en `window-state.json`; se ignoran si quedan fuera de todas las pantallas |
| Salir | Cierra la ventana a la bandeja; `Salir` (bandeja o `window.gsDot.quit()`) termina la app y el daemon si lo arrancó ella |

### Atajo, daemon y clave

No hay UI para esto: se edita `settings.json` en la carpeta de datos de la app
(`${XDG_CONFIG_HOME:-~/.config}/gs-dot-desktop/settings.json`):

```json
{
  "shortcut": "Control+Alt+Space",
  "daemonUrl": "http://127.0.0.1:4318",
  "tokenFile": "/ruta/a/gs-dot/token"
}
```

- `shortcut`: cualquier acelerador de Electron vale (`Super+Shift+D`, `Control+Alt+T`, …). Se aplica al arrancar. Si el
  atajo está ocupado por otra aplicación, la app intenta el valor por defecto y, si tampoco, avisa por consola y deja
  sólo la bandeja. El archivo se crea con el valor por defecto la primera vez.
- `daemonUrl` (o `GS_DOT_URL`): a qué daemon conectarse. Sin él se usa `http://127.0.0.1:${GS_DOT_PORT:-4318}`. Las
  barras finales se recortan, así el panel carga `<daemonUrl>/?shell=desktop` y nunca `//?shell=desktop`.
- `tokenFile` (o `GS_DOT_TOKEN_FILE`): dónde está la clave de acceso. Sin él se usa
  `<GS_DOT_CONFIG_DIR o $XDG_CONFIG_HOME/gs-dot>/token`, que es la del daemon del host.

Si configurás `daemonUrl`, la app **nunca arranca un daemon propio**: se conecta al que ya está escuchando (por ejemplo
el de un contenedor con el puerto publicado) y verifica su clave antes de dar permisos.

### Adjuntarse a un daemon en Docker

El contenedor de `docker compose` (ver el README principal, «Docker») es un daemon más: la app no arranca uno propio y
verifica su clave contra él. La clave del contenedor vive en `${GS_DOT_DATA_DIR:-<repo>/data}/config/token` —archivo
`0600` dentro de un directorio `0700`, propiedad de tu usuario; adentro lo escribe el daemon con tu uid (`GS_DOT_UID`, 1000 por defecto)— y el
launcher lo crea así antes de arrancar el contenedor.

Con `settings.json` (`~/.config/gs-dot-desktop/settings.json`):

```json
{
  "shortcut": "Control+Alt+Space",
  "daemonUrl": "http://127.0.0.1:4318",
  "tokenFile": "<repo>/data/config/token"
}
```

O con variables de entorno, sin tocar el archivo:

```sh
cd desktop
GS_DOT_URL=http://127.0.0.1:4318 GS_DOT_TOKEN_FILE=<repo>/data/config/token npm start
```

O todo junto con el launcher, que crea el directorio de la clave, arranca el contenedor y abre la app ya adjuntada:

```sh
scripts/gs-dot.sh docker open        # `docker open gpu` para el perfil CUDA
```

- Si cambiás el puerto publicado (`GS_DOT_PUBLISHED_PORT=4430 scripts/gs-dot.sh docker up`), usá ese mismo puerto en
  `daemonUrl`: el launcher agrega ese origen a `GS_DOT_ALLOWED_ORIGINS` y el daemon lo acepta (a mano, agregalo vos).
- En este modo la app **no** detiene el contenedor al salir: sólo mata el daemon que arrancó ella misma.
- La defensa extra de `/proc` no puede ver el socket que publica `docker-proxy` (corre como root), así que decide la
  prueba HMAC de la clave; el selftest lo informa como «el que escucha no se ve en /proc».

## Daemon

Al arrancar, la app:

1. Mira si algo escucha en `127.0.0.1:${GS_DOT_PORT:-4318}`. Si sí, **espera** a que `/health` responda (puede ser un
   daemon que todavía está arrancando) y nunca levanta un segundo daemon en ese puerto.
2. Si el puerto está libre, **arranca** `<repo>/.venv/bin/python -m app.main` con `cwd <repo>/backend`
   (`<repo>` se resuelve subiendo un nivel desde `desktop/`; el intérprete se puede cambiar con `GS_DOT_PYTHON`).
3. Espera a `/health` hasta **60 s**. Si el proceso muere (código o señal) o no responde, muestra un diálogo con el
   error y la ruta del log, y sale.
4. **Verifica que el daemon tiene la clave de acceso** (`lib/auth.js`), antes de cargar la página y otra vez en cada
   pedido de permiso. La app lee la clave del archivo (arriba), pero **no se la manda a nadie hasta que el servidor le
   demuestre tenerla**: manda `POST /auth/proof` con un nonce nuevo de 32 bytes y **sin `Authorization` ni ningún
   material de la clave**; el daemon responde `HMAC-SHA256(clave, "gs-dot/server-proof/v1:" + nonce)` y la app lo
   compara con su propio cálculo en tiempo constante. El prefijo de dominio impide que esa respuesta sirva como
   credencial de cliente; el nonce nuevo impide repetir una respuesta capturada; y como la clave nunca viaja antes de
   la prueba, un impostor en el puerto no puede robarla. Costo medido: ~1 ms (selftest: 20 corridas, mediana 1,0 ms,
   peor 4,1 ms).
5. Como defensa **extra** local (no obligatoria), en Linux mira el dueño del socket en `/proc`: si el proceso que
   escucha es de tu usuario y no es un daemon de este repo, lo rechaza; si no se puede ver (otro usuario, o
   `docker-proxy` de root en Docker) **se permite** y decide la prueba criptográfica de la clave; para un `daemonUrl`
   que no es loopback, `/proc` no puede decir nada y también decide la prueba. Sólo un `ok: false` de `/proc` (un
   proceso visible de tu usuario que no es este daemon) bloquea.
6. El panel se carga como `<daemonUrl>/?shell=desktop#token=<clave>` **sólo después de una prueba exitosa**: la UI
   guarda la clave en `sessionStorage` y la borra de la barra de direcciones. La ventana no puede navegar a otro origen
   ni abrir ventanas.

Riesgo residual documentado: si `daemonUrl` apunta a un intermediario que reenvía la prueba a un daemon real y sus
respuestas de vuelta, la app no puede distinguirlo de ese daemon (el relay no ve la clave, pero puede hablar con el
daemon en tu nombre). Usá una URL local o la de tu propio contenedor, no un proxy de terceros.
7. **Sólo mata el daemon que arrancó él** (también si se cierra mientras arranca), en `before-quit`: `SIGTERM`, y
   `SIGKILL` si sigue vivo 5 s después. Un daemon que ya estaba corriendo (por ejemplo
   `cd backend && ../.venv/bin/python -m app.main`) sigue vivo.

La salida del daemon (stdout y stderr, con prefijo `[out]` / `[err]`) se escribe en:

```
${XDG_CONFIG_HOME:-~/.config}/gs-dot-desktop/logs/daemon.log
```

Dónde vive todo lo de la app:

```
~/.config/gs-dot-desktop/
├── settings.json        atajo global, daemonUrl, tokenFile
├── window-state.json    posición/tamaño del panel
└── logs/daemon.log      salida del daemon cuando lo arranca la app
```

La clave de acceso la crea el daemon y vive en **`~/.config/gs-dot/token`** (archivo `0600`, directorio `0700`; o bajo
`GS_DOT_CONFIG_DIR`). La app de escritorio la lee de ahí; el navegador la recibe por `#token=` en la URL. Nunca se
escribe en los logs: el daemon imprime la URL con la clave **por stdout con `print`** sólo cuando stdout es una
terminal y no está en Docker (`GS_DOT_VPS=1` lo desactiva); el logging, en cualquier nivel, sólo lleva la ruta del
archivo.

## Permisos y seguridad

- `nodeIntegration: false`, `contextIsolation: true`, `sandbox: true` en el renderer.
- La autoridad es la **prueba de la clave** (HMAC con prefijo de dominio en `/auth/proof`, arriba), no el dueño del
  socket.
- `setPermissionRequestHandler` / `setPermissionCheckHandler` (vía `lib/permissions.js`): se concede **sólo** `media`
  (audio) y `display-capture`, **sólo** al origen del daemon, y **sólo** si la última prueba de la clave fue buena. La
  cámara se deniega siempre: el pedido trae `mediaTypes: ['video']` y la verificación síncrona trae el singular
  `mediaType: 'video'` (ambos se miran); un `mediaType: 'unknown'` conserva la semántica de sólo audio. Cualquier otro
  permiso también se deniega. Cada concesión vuelve a verificar la clave con un nonce nuevo (el check síncrono de
  Electron sólo puede mirar el resultado cacheado).
- Navegación: `will-navigate` y `will-redirect` se cancelan si el destino no es el origen del daemon;
  `setWindowOpenHandler` deniega todas las ventanas (`window.open`).
- `getDisplayMedia`: en macOS 15+ usa el selector nativo (el handler no se invoca; los handlers de permisos exigen
  origen del daemon y prueba fresca de la clave); en el resto, el handler devuelve la pantalla principal.

## Contrato del preload

`preload.js` expone exactamente esto en el mundo del renderer:

```js
window.gsDot = {
  platform: 'linux',   // process.platform: 'linux' | 'darwin' | 'win32'
  hide(): void,        // minimiza el panel al dock; se reabre desde el dock, el atajo o la bandeja
  quit(): void,        // cierra la app (y el daemon, si lo arrancó ella)
  requestKey(): void,  // el panel arrancó sin clave: la app vuelve a verificar el daemon y lo recarga con
                       // #token= (como mucho una vez cada 10 s; sólo desde el panel del origen del daemon)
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

### Cómo lo usa la UI web

Ya está implementado en `web/app.js`: dentro del shell en Linux, la fuente «Pestaña o sistema» captura el dispositivo
«GS Dot system audio» con `getUserMedia` (no `getDisplayMedia`, que acá no trae audio). El panel tiene un selector de
dispositivo de entrada que lista esa fuente y los micrófonos, y recuerda el último elegido. En `?shell=desktop` el
botón «ocultar panel» llama a `window.gsDot.hide()`.

### Windows

En Windows está el loopback de Electron: el handler de `getDisplayMedia` devuelve la pantalla principal con
`audio: 'loopback'`. `GS_DOT_LOOPBACK=1` fuerza `audio: 'loopback'` en cualquier plataforma (escape hatch); en macOS 15+ además desactiva el selector nativo y vuelve al handler propio.

### Audio del sistema en macOS

En macOS 15+ `web/app.js` pide `getDisplayMedia({ video: true, audio: true })` y Electron usa el selector nativo
(`useSystemPicker: true`), que dispara el permiso TCC y saltea el handler; la puerta de seguridad queda en los
handlers de permisos (origen del daemon y prueba fresca de la clave en cada concesión). En macOS 13-14 el handler
propio devuelve la pantalla principal con `audio: 'loopback'` bajo las mismas reglas.

Requisitos y límites:

- **macOS 13 Ventura o posterior**: Apple expone ScreenCaptureKit; en macOS 12.7.6 y anteriores el audio del sistema
  requiere una kext firmada y Chromium/Electron no la provee, así que la app no promete loopback ahí (el handler
  devuelve sólo vídeo y el panel avisa). La política está en `lib/display-media.js`.
- **macOS 14.2 Sonoma o posterior**: Chromium (Electron 39+) usa por defecto la **CoreAudio Tap API**
  (`NSAudioCaptureUsageDescription` en `Info.plist`), condicionada al permiso TCC «Grabación de audio del sistema»
  («System Audio Recording»). No hay fallback automático a ScreenCaptureKit si el tap falla. El `Electron.app` que
  instala `npm install` ya trae `NSAudioCaptureUsageDescription` en su `Info.plist`.
- **Permiso**: Ajustes del Sistema → Privacidad y seguridad → Grabación de pantalla y audio del sistema (macOS 15+;
  en versiones anteriores «Grabación de pantalla» y/o «Grabación de audio del sistema»). Si se concede después de un
  intento fallido, reiniciar la app. Con `electron .` desde una terminal/IDE, la documentación de Electron advierte
  que macOS atribuye el permiso al proceso responsable (la terminal/IDE), que también debe llevar
  `NSAudioCaptureUsageDescription` y estar autorizada; el prompt TCC puede no salir para `Electron.app`.
- Si la pista de audio no llega o nace en estado `ended` (permiso denegado o macOS anterior a 13), el panel muestra
  un mensaje en español con la versión mínima (macOS 13.0) y la ruta de Ajustes donde habilitar el permiso.
- **macOS 15+ (selector nativo)**: `useSystemPicker: true`; el handler no se invoca, el picker nativo pide el
  permiso TCC y los handlers de permisos exigen origen del daemon + prueba fresca de la clave.
- **macOS 13-14 (`useSystemPicker: false`)**: límite conocido de Electron 45 (`electron/electron#52738`): el track
  de loopback puede nacer `ended` sin muestras porque el probe TCC de CoreAudio Tap sólo corre desde el picker nativo.

## Variables de entorno

| Variable | Por defecto | Qué hace |
| :-- | :-- | :-- |
| `GS_DOT_PORT` | `4318` | Puerto del daemon al que se conecta o que arranca |
| `GS_DOT_URL` | — | URL del daemon al que conectarse (equivale a `daemonUrl`); no arranca uno propio |
| `GS_DOT_TOKEN_FILE` | `<config dir>/token` | Archivo con la clave de acceso (equivale a `tokenFile`) |
| `GS_DOT_CONFIG_DIR` | `~/.config/gs-dot` | Dónde busca la clave por defecto |
| `GS_DOT_PYTHON` | `<repo>/.venv/bin/python` | Intérprete con el que se arranca el daemon |
| `GS_DOT_SELFTEST` | — | `1`: comprueba todo, escribe `/tmp/gs-dot-selftest.json` + `.png` y sale |
| `GS_DOT_NO_SYSTEM_AUDIO` | — | `1`: no crea la fuente virtual de PipeWire |
| `GS_DOT_LOOPBACK` | — | `1`: fuerza `audio: 'loopback'` en `getDisplayMedia` |
| `GS_DOT_TRANSPARENT` | — | `1`: ventana con fondo transparente (necesita compositor) |

## Selftest

```sh
cd desktop
node --test                          # clave/prueba HMAC y política de permisos (sin Electron)
GS_DOT_SELFTEST=1 npm start          # también: npm run selftest
```

Comprueba que el daemon responde `/health`, que la app **verificó la clave** contra él (y que un impostor HTTP que
responde `/health` **no** pasa la prueba HMAC), cuánto cuesta verificar (20 corridas, mínimo/mediana/peor), que el panel
cargó la página del daemon (`did-finish-load` con la URL), que **la ventana no puede navegar a otro origen** ni abrir
ventanas, que **la cámara se deniega**, que el atajo global está registrado (`globalShortcut.isRegistered`), que
`window.gsDot` existe y que `hide()` cruza el IPC, y enumera y prueba los dispositivos de audio (micrófono,
`getDisplayMedia` y la fuente del sistema). Escribe `/tmp/gs-dot-selftest.json` y una captura del panel en
`/tmp/gs-dot-selftest.png` (la ruta exacta se imprime por consola; `os.tmpdir()` puede apuntar a un directorio temporal
privado), y termina con código 0 si todo está bien. La clave nunca aparece en el informe (la URL se guarda sin hash).

> Nota: `pw-loopback` sale inmediatamente si se le cierra la entrada estándar, por eso el shell lo lanza con
> `stdio: ['pipe', …]`.

## Limitaciones conocidas

- El panel es la UI web del daemon: si el daemon no está, el panel no tiene nada que mostrar (la app avisa y sale si no
  puede arrancarlo).
- `getDisplayMedia` en el shell siempre comparte **la pantalla principal**; no hay selector de ventana.
- Audio del sistema: en Linux sólo a través de la fuente virtual PipeWire (ver arriba); en Windows con loopback;
  en macOS 15+ con el selector nativo y en macOS 13-14 con loopback de `getDisplayMedia` (CoreAudio Tap y su permiso
  TCC), no verificado en una Mac real desde este repo.
- COOP/COEP, CORS y demás no se tocan: el panel habla con el daemon por su origen normal (`127.0.0.1`).
- La ventana no puede navegar a otro origen ni abrir ventanas: si algo necesita un enlace externo, usá el navegador.
- No hay empaquetado (`.deb`, `.AppImage`, instalador): es una app de desarrollo (`npm start`).

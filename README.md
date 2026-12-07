# GS Dot · Transcriptor

Un asistente que **escucha** (el audio del sistema o tu micrófono), **transcribe en tiempo real** lo que oyes y lo **traduce en vivo** entre inglés y español. Aparece como un panel flotante encima de lo que estés haciendo, igual que [Gentle Dot](https://github.com/Gentleman-Programming/gentle-dot): `Ctrl+Alt+Space` lo abre y lo esconde, y adentro tiene ▶ / ❚❚ / ■.

Sigue la misma idea que Gentle Dot: un daemon levanta el motor del agente (**Gentle Shell / Pi en modo RPC**) como proceso hijo y lo expone a la UI por WebSocket. El daemon corre **en tu máquina**, con tu propio home de Gentle Shell, así que traduce con cualquier modelo que uses en la terminal, **`claude-bridge` incluido**. El modelo se elige desde los ajustes del dot (⚙) y las cuentas del motor se pueden iniciar desde ahí mismo (**Cuentas**).

```
App de escritorio (Electron)              Daemon en el host (FastAPI)
┌──────────────────────────────┐  PCM   ┌─────────────────────────────────────────────────┐
│ Ctrl+Alt+Space · bandeja     │ 16 kHz │ Whisper en GPU (streaming, LocalAgreement)      │
│ Panel siempre encima         │──WS───▶│   ├─▶ "partial" (texto vivo)                    │
│  Transcripción │ Traducción  │◀─JSON──│   └─▶ "segment" ─▶ gentle-shell --mode rpc      │
│  ⚙ modelo · fuente · idiomas │        │                    └─▶ "translation_delta"      │
└──────────────────────────────┘        └─────────────────────────────────────────────────┘
```

## Uso rápido

```sh
scripts/gs-dot.sh
```

La primera vez crea `.venv`, instala las dependencias de Python (más las librerías CUDA si hay una GPU NVIDIA) y Electron. Después abre el dot. Las siguientes veces arranca directo.

1. `Ctrl+Alt+Space` (o el ícono de la bandeja) muestra u oculta el panel.
2. Elegí la fuente:
   - **Pestaña o sistema:** lo que suena en tu PC (reuniones, videos). En Linux la app crea el dispositivo «GS Dot system audio» con PipeWire.
   - **Micrófono.**
3. Elegí el idioma que se habla (o «Detectar») y a cuál traducir.
4. **▶**: la transcripción aparece mientras se habla (el texto aún no confirmado se ve atenuado) y cada línea se traduce apenas se confirma. **❚❚** pausa, **■** detiene y termina lo pendiente.
5. **⚙ Ajustes:** dos pestañas. **Modelo** lista lo que ofrece tu Gentle Shell, agrupado por proveedor y con filtro: el cambio aplica al instante sin reiniciar y queda guardado en `~/.config/gs-dot/settings.json`. **Cuentas** inicia sesión en el motor (ver [Cuentas](#cuentas)).

El ▶ queda deshabilitado mientras el modelo de Whisper carga. La primera vez lo descarga (~480 MB). Nunca se encola audio que no se puede procesar.

Otros modos del lanzador:

```sh
scripts/gs-dot.sh setup    # solo prepara el entorno
scripts/gs-dot.sh daemon   # solo el daemon; abrí la URL que imprime (lleva #token=<clave>)
```

En el navegador funciona igual, salvo el atajo global y el panel encima de todo. Ahí, para el audio del sistema, compartí una pestaña con «Compartir audio». El daemon pide la **clave de acceso**: abrí `http://127.0.0.1:4318/#token=<clave>` (la clave está en `~/.config/gs-dot/token`) y la UI la guarda sólo para esa pestaña y la borra de la barra de direcciones.

## Latencia

Medido con un discurso real en una GTX 1650 (Whisper `small`, `int8_float16`):

| | Detrás del audio |
| :-- | :-- |
| Primer texto parcial | ~1.5 s |
| Texto parcial mientras se habla | ~1.0–1.6 s |
| Línea confirmada | ~1.4–1.6 s (peor caso ~2.8 s) |
| Traducción completa (`opencode-go/claude-haiku-5-5`) | ~2.1 s (peor caso ~2.9 s) |
| Traducción completa (`claude-bridge/claude-haiku-5-5`) | ~3.5 s (peor caso ~4.1 s) |

"Pocos ms" no es físicamente alcanzable: una palabra tiene que oírse antes de transcribirse, y un LLM tarda cientos de ms en responder. Si se confirman varias líneas mientras el modelo está ocupado, se traducen juntas en un solo pedido, así nunca se acumula atraso. Sin GPU, Whisper corre en CPU (`int8`) y es más lento.

## Configuración

Lo que se usa día a día (modelo de traducción, fuente, idiomas, dispositivo) se elige **dentro del dot**. Las variables de entorno quedan para ajustes avanzados:

| Variable | Por defecto | Qué hace |
| :-- | :-- | :-- |
| `GS_DOT_PORT` | `4318` | Puerto del daemon (solo `127.0.0.1`) |
| `TRANSLATOR` | `pi` | `pi` traduce con Gentle Shell; `none` solo transcribe |
| `TRANSLATOR_CMD` | `gentle-shell --` | Comando del motor (también sirve `pi`, sin el `--`: ahí separa argumentos del motor, no del envoltorio) |
| `TRANSLATOR_MODEL` | — | Modelo inicial si nunca elegiste uno en ⚙; si no, el modelo por defecto del motor |
| `TRANSLATOR_TIMEOUT_S` | `45` | Tiempo máximo por traducción |
| `TRANSLATOR_RESET_EVERY` | `25` | Cada N traducciones abre una sesión nueva para que el costo no crezca |
| `STT_PROVIDER` | `local` | `local` (faster-whisper) u `openai` (sin timestamps por palabra, no recomendado en tiempo real) |
| `WHISPER_MODEL` | `small` | `tiny`, `base`, `small`, `medium`, `large-v3`, `distil-large-v3` |
| `WHISPER_DEVICE` | `auto` | `auto`, `cuda` o `cpu` (si CUDA falla, cae a CPU) |
| `WHISPER_COMPUTE_TYPE` | `default` | `int8_float16` en GPU, `int8` en CPU |
| `STREAM_INTERVAL_S` | `0.6` | Cada cuánto audio nuevo se re-transcribe |
| `MAX_WINDOW_S` | `15` | Ventana máxima antes de forzar la confirmación |
| `MIN_SILENCE_MS` | `600` | Silencio que cierra una línea |
| `GS_DOT_CONFIG_DIR` | `~/.config/gs-dot` | Dónde se guardan los ajustes y la clave de acceso (`token`) |
| `GS_DOT_ENGINE_HOME` | — | Home **propio** del motor (cuentas, ajustes y sesiones de Pi aparte de tu Gentle Shell). Sin esto el motor usa tu home de siempre |
| `GS_DOT_AUTH_CMD` | `node <repo>/auth-helper/src/cli.js` | Ayudante de Cuentas (Node); habla JSONL por stdin/stdout |
| `GS_DOT_PI_SDK` | — | Ruta o nombre del paquete `@earendil-works/pi-coding-agent` que usa el ayudante (si no, el que tenga instalado `auth-helper`) |
| `GS_DOT_AUTH_TIMEOUT_S` | `600` | Tiempo máximo de un inicio de sesión antes de matar el ayudante |
| `GS_DOT_ALLOWED_ORIGINS` | — | Orígenes extra que pueden llamar `/api/*` y `/ws` (lista JSON o separada por comas). `http://127.0.0.1:<puerto>`, `http://localhost:<puerto>` y `http://[::1]:<puerto>` valen siempre |
| `GS_DOT_VPS` | — | `1`: nunca imprime la URL con la clave (servidores, Docker, logs compartidos) |

La app de escritorio tiene su propia configuración (atajo global, posición del panel) en `~/.config/gs-dot-desktop/`. Ver [desktop/README.md](desktop/README.md).

## Seguridad de la app de escritorio

El daemon no confía en quién lo arrancó sino en una **clave de acceso**. En el primer arranque crea 256 bits
aletorios (`secrets.token_urlsafe(32)`) en `~/.config/gs-dot/token` —archivo `0600` dentro de un directorio `0700`,
o bajo `GS_DOT_CONFIG_DIR`— y la reutiliza siempre; dos daemons que comparten carpeta comparten clave. La creación es
atómica (se escribe la clave completa en un archivo temporal privado y recién entonces se enlaza como `token`), así que
dos arranques simultáneos nunca leen una clave a medio escribir: uno gana y el otro lee la suya completa. Si el archivo
es de tu usuario pero tiene permisos más abiertos, se corrige a `0600` (con un aviso); si el directorio es tuyo pero
está abierto, se vuelve a `0700`; si el archivo o el directorio son de otro usuario, o el archivo está vacío, el daemon
se niega a arrancar con un error claro. La clave nunca se escribe en un log: en una terminal interactiva el daemon
imprime `http://127.0.0.1:4318/#token=<clave>` una vez **por stdout con `print`** (no por logging); en Docker, en un
pipe o con `GS_DOT_VPS=1` imprime sólo la ruta del archivo, y el logging en cualquier nivel sólo lleva la ruta.

- **Web:** la UI toma `#token=` de la URL, lo guarda en `sessionStorage` y lo borra con `history.replaceState`; manda
  `{"type":"hello","token":…}` como primer mensaje del WebSocket y `Authorization: Bearer` en cada `fetch`. Sin clave
  o con una clave rechazada (cierre `4401`) muestra «falta la clave de acceso», dice dónde encontrarla y no reintenta
  en bucle.
- **App de escritorio:** lee la clave del archivo, pero **no se la manda a nadie hasta que el servidor demuestre
  tenerla**. Primero pide `POST /auth/proof` (sin `Authorization`, sin ningún material de la clave) con un nonce nuevo
  de 32 bytes, y el daemon responde `HMAC-SHA256(clave, "gs-dot/server-proof/v1:" + nonce)`. La app calcula lo mismo y
  compara en tiempo constante; sólo después de eso carga el panel con `#token=`. Un impostor escuchando en el puerto no
  ve la clave ni puede pasar: no la tiene, repetir una respuesta vieja falla porque el nonce es nuevo, e inventarla no
  coincide. El prefijo de dominio hace que esa respuesta jamás sirva como credencial de cliente. Cuesta ~1 ms por
  verificación (selftest: 20 corridas, mediana 1,0 ms, peor 4,1 ms). La comprobación del dueño del socket en `/proc`
  queda como defensa extra cuando el que escucha se ve ahí y es de tu usuario; si no se ve (Docker publica con
  `docker-proxy`, que corre como root) se permite y la autoridad es la prueba criptográfica de la clave.
- **Riesgo residual (relay):** si el `daemonUrl` configurado apunta a un intermediario que reenvía la prueba a un daemon
  real y devuelve sus respuestas, la app no puede distinguirlo de ese daemon. Usá una URL local o la del contenedor
  propio, no un proxy de terceros; el relay sigue sin ver la clave, pero puede hablar con el daemon en tu nombre.
- **Permisos del panel:** sólo micrófono (audio) y captura de pantalla, sólo en el origen del daemon. La cámara
  (`getUserMedia({video:true})`) se deniega tanto si Electron la reporta como `mediaTypes:['video']` (pedido) como
  `mediaType:'video'` (verificación); un tipo `unknown` conserva la semántica de sólo audio. La ventana no puede navegar
  a otro origen (`will-navigate`/`will-redirect`) y no puede abrir ventanas (`window.open` → denegado).
- **Origen:** `/api/*`, `/ws` y `/auth/proof` aceptan un `Origin` de `127.0.0.1:<puerto>`, `localhost:<puerto>`,
  `[::1]:<puerto>` o de `GS_DOT_ALLOWED_ORIGINS`; cualquier otro recibe 403 (o cierre `4403` en el WebSocket). Los
  pedidos sin `Origin` (curl, scripts) siguen necesitando la clave salvo en `/auth/proof`.

Detalle en [desktop/README.md](desktop/README.md).

## Cuentas

El motor (Gentle Shell / Pi) sólo traduce con las cuentas que tiene firmadas en su `auth.json`. El dot puede
firmarlas sin abrir una terminal: **⚙ → Cuentas** lista los proveedores del motor con su estado (conectado o no) y
ofrece **Iniciar sesión** (OAuth, con enlace de autorización o código de dispositivo) y **API key**.

- **Cómo funciona:** el daemon levanta un ayudante en Node (`auth-helper/`) que usa el SDK de Pi
  (`ModelRuntime.create({authPath, modelsPath}).login(...)`) sobre el **mismo `auth.json`** que lee el motor RPC. Los
  enlaces, códigos y preguntas se muestran en el panel; las respuestas viajan una sola vez y nunca se registran en logs.
  El formato del archivo, el bloqueo entre procesos y los permisos `0600` los pone el SDK, no el dot.
- **Después de firmar** el motor se reinicia cuando está ocioso (una traducción en curso termina antes), se vuelve a
  listar `/api/models` y se reaplica el modelo guardado; si no había ninguno, queda el que el motor elija.
- **Sin la suscripción de Claude:** el proveedor `anthropic` sólo admite **API key** desde el dot; su OAuth de
  suscripción no se ofrece (igual que en Gentle Dot, que no puede usarlo legalmente fuera de su propio flujo). En la
  terminal podés seguir usando `/login` como siempre.
- **Home del motor:** por defecto el dot usa **tu** home de Gentle Shell (`gentle-shell --version --json` dice cuál es,
  o `PI_CODING_AGENT_DIR`), y la pestaña avisa que lo que cambies ahí también cambia en tu terminal — sigue siendo
  válido y es lo que mantiene `claude-bridge` funcionando. Con `GS_DOT_ENGINE_HOME=<dir>` el motor arranca con un home
  propio y las cuentas del dot viven en `<dir>/auth.json`, separadas de las tuyas: eso es lo que usa el modo Docker,
  donde se firma **dentro** del contenedor. El home se le pasa al motor de dos formas a la vez: el flag de los
  envoltorios conocidos (`gentle-shell --home <dir>` / `pi --agent-dir <dir>`) y `PI_CODING_AGENT_DIR=<dir>` en el
  entorno del proceso, que es lo que hereda cualquier otro envoltorio (por ejemplo `TRANSLATOR_CMD="node cli.js"`) y
  lo que Pi lee como su `--agent-dir`. Si el comando del motor fija **otro** home (`--home`/`--agent-dir`), el dot se
  niega a arrancarlo con un mensaje claro en `/api/status` en vez de ignorar `GS_DOT_ENGINE_HOME` en silencio.
- **Cerrar sesión** borra la credencial guardada de ese proveedor (las variables de entorno y `models.json` no se
  tocan).
- **Requisito:** el ayudante necesita Node 22+ y el SDK de Pi (se instala con `cd auth-helper && npm install`, o se
  apunta `GS_DOT_PI_SDK` a un paquete ya instalado). Si falta, la pestaña dice qué hacer en vez de fallar en silencio.

## Docker (modo servidor, opcional)

Para correrlo en un servidor:

```sh
PI_AUTH_FILE=~/.gentle-shell/agent/auth.json docker compose up -d --build
# la clave del contenedor (la crea él, la reutiliza siempre):
docker compose exec gs-dot cat /home/app/.config/gs-dot/token
# http://localhost:4318/#token=<clave> en el navegador
```

- El contenedor monta tu `auth.json` en solo lectura y lo copia adentro.
- Usá un proveedor con **API key**: los tokens OAuth rotan en el host y la copia del contenedor queda invalidada (`invalidated oauth token`).
- `claude-bridge` **no** funciona en Docker: necesita Claude Code y tu login del host. Para eso está el modo host.
- `GS_DOT_ENGINE_HOME` ya le da al daemon un home propio para firmar cuentas adentro (ver [Cuentas](#cuentas));
  montar tu `auth.json` deja de ser necesario en cuanto la imagen use ese modo.
- La imagen usa CPU para Whisper.
- El audio del sistema en Docker no existe: el contenedor no ve tu PipeWire.
- La app de escritorio puede conectarse a un daemon que no arrancó ella (por ejemplo el del contenedor con el puerto
  publicado): `daemonUrl` + `tokenFile` en `~/.config/gs-dot-desktop/settings.json`, o `GS_DOT_URL` /
  `GS_DOT_TOKEN_FILE`. En ese modo nunca levanta un daemon propio y verifica la clave del otro antes de dar micrófono
  o pantalla.

## Desarrollo

```sh
scripts/gs-dot.sh setup
.venv/bin/pip install -r backend/requirements-dev.txt
cd backend && ../.venv/bin/pytest -q       # 133 tests: streaming, sesión, ajustes, API, clave de acceso, Cuentas y RPC con un Pi falso

cd ../auth-helper && npm install && node --test   # 14 tests del ayudante de Cuentas (ModelRuntime falso, sin red)

# prueba E2E: manda un audio al WebSocket a velocidad real y mide la latencia
ffmpeg -i voz.wav -ac 1 -ar 16000 -f s16le /tmp/voz.pcm
../.venv/bin/python ../scripts/ws_smoke.py /tmp/voz.pcm --target es --realtime   # lee la clave del archivo
../.venv/bin/python ../scripts/ws_smoke.py /tmp/voz.pcm --token <clave>          # o se la pasás

cd ../desktop && node --test               # 33 tests: clave/prueba HMAC, política de permisos y settings
cd ../desktop && GS_DOT_SELFTEST=1 npm start   # autoprueba de la app de escritorio
```

## Cómo funciona

- **Captura:** el `AudioWorklet` mezcla a mono, baja a 16 kHz, convierte a PCM16 y envía bloques de ~100 ms.
- **Transcripción en streaming (`backend/app/streaming.py`):** cada ~0.6 s de audio nuevo se re-transcribe la ventana sin confirmar, con el texto ya confirmado como contexto. Las palabras que coinciden en dos hipótesis seguidas se **confirman** (LocalAgreement-2); el resto es el **parcial**. Una línea se cierra en la puntuación, en una pausa o al pausar o detener.
- **Whisper en GPU (`backend/app/stt/`):** las librerías CUDA vienen de pip (`requirements-gpu.txt`) y se precargan solas. El modelo se carga una sola vez y ▶ espera a que esté listo.
- **Traducción (`backend/app/translate/pi_rpc.py`):** un proceso `gentle-shell -- --mode rpc --no-session --no-tools --no-skills --no-context-files --thinking off` vive todo el tiempo. Cada línea confirmada sale como un `prompt` JSONL, con las dos líneas anteriores como contexto, y los `text_delta` se reenvían al panel. El modelo se cambia por RPC (`get_available_models` / `set_model`) sin reiniciar. Si el proceso se cae, se reinicia y vuelve a aplicar el modelo guardado. Con `GS_DOT_ENGINE_HOME` se le agrega el flag del home propio y `PI_CODING_AGENT_DIR` en el entorno (`backend/app/engine_home.py`).

### Protocolo WebSocket (`/ws`)

El primer mensaje del cliente tiene que ser el hello con la clave, dentro de 5 s. Si falta, llega tarde, no es JSON o
la clave no coincide, el servidor cierra con **4401** y no manda nada (ni el `hello` de estado). Si el `Origin` no está
permitido, cierra con **4403**.

| Cliente → servidor | |
| :-- | :-- |
| `{"type":"hello","token":"<clave>"}` | **obligatorio primero**; habilita el resto del protocolo |
| binario | PCM16 LE, mono, 16 kHz, sólo después del hello |
| `{"type":"start","targetLang":"es","sourceLang":"auto"}` | ▶ (se rechaza con `error` `code:"not_ready"` si el modelo está cargando) |
| `{"type":"pause"}` / `{"type":"resume"}` / `{"type":"stop"}` | ❚❚ / ▶ / ■ |
| `{"type":"config","targetLang":"en","sourceLang":"es"}` | Cambia de idioma en caliente |
| `{"type":"auth_list"}` | Pide los proveedores del motor con sus métodos de inicio de sesión (S3) |
| `{"type":"auth_login","providerId":"x","method":"oauth"|"api_key"}` | Empieza un inicio de sesión (uno por vez en todo el daemon) |
| `{"type":"auth_answer","id":1,"value":"…"}` | Responde el `prompt` con ese `id` (una sola vez; no se registra) |
| `{"type":"auth_cancel"}` | Cancela y mata el ayudante |
| `{"type":"auth_logout","providerId":"x"}` | Borra la credencial guardada de ese proveedor |

| Servidor → cliente | |
| :-- | :-- |
| `hello` | Estado de los motores y modelo actual; **sólo después de un hello válido** |
| `state` | `idle`, `listening`, `paused`, `stopping` |
| `partial` | `{id, text, lang, stable}`: cola viva de la línea en curso (reemplaza, no suma) |
| `segment` | `{id, text, lang, start, end}`: línea confirmada |
| `translation_delta` / `translation` | `{ids, id, delta}` / `{ids, id, text, targetLang, skipped?}`; `ids` lista las líneas agrupadas |
| `settings` | `{translatorModel}` cuando cambia el modelo |
| `auth_providers` | `{mode:"host"|"private", home, providers:[{id,name,methods,connected,source?,type?,unsupported?}]}`; nunca lleva secretos |
| `auth_event` | `{kind:"auth_url"|"device_code"|"prompt"|"progress", …}`: `url`/`instructions`, `code`/`url`, `id`/`message`/`secret`/`input`/`options`, `message` |
| `auth_done` | `{ok, error?}`: resultado de un inicio/cierre de sesión |
| `error` | `{scope, code?, message, id?, ids?}`; `scope:"auth"` para un uso inválido del protocolo de Cuentas |
| `error` | `{scope, code?, message, id?, ids?}` |

### API HTTP

Todas las rutas `/api/*` exigen `Authorization: Bearer <clave>`: sin clave o con una incorrecta responden **401**. Si el
pedido trae `Origin`, tiene que ser `http://127.0.0.1:<puerto>`, `http://localhost:<puerto>`, `http://[::1]:<puerto>` o
uno de `GS_DOT_ALLOWED_ORIGINS` (si no, **403**). `/health` queda abierto y no revela nada más que `{"ok":true}`; los
archivos de la UI también, porque no llevan ningún secreto (la clave llega por `#token=`). `/auth/proof` queda fuera de
`/api/*`: es la única ruta sin clave, porque su trabajo es justamente que el servidor demuestre tenerla.

| | |
| :-- | :-- |
| `GET /health` | `{"ok":true}`, sin clave |
| `POST /auth/proof` | `{"nonce":"…"}` (16 a 512 caracteres) → `{"algorithm":"hmac-sha256","proof":"…"}`, donde `proof` es `HMAC-SHA256(clave, "gs-dot/server-proof/v1:" + nonce)`; sin clave y con la misma lista de orígenes. Lo usa la app de escritorio antes de mandar la clave |
| `GET /api/status` | Estado de los motores, modelo actual y `modelError` |
| `GET /api/models` | `{current, models:[{provider,id,name,...}]}` |
| `GET` / `PUT /api/settings` | `{translatorModel}`; un modelo que no está disponible o una clave desconocida devuelven 400 y no se guarda nada |

## Limitaciones conocidas

- Traducir necesita conexión (usa tus cuentas). Transcribir funciona offline.
- El selector de modelos lista todo lo que conoce el motor, incluidos proveedores en los que no tenés sesión. Esos fallan al traducir, el error se ve en el panel y se arreglan desde **Cuentas**.
- Cambiar de modelo mientras se traduce espera a que termine la traducción en curso (hasta `TRANSLATOR_TIMEOUT_S`).
- El audio del sistema en Linux sigue al dispositivo de salida que estaba por defecto al abrir la app. Si cambiás de salida, reabrí la app.
- Sin clave de acceso no hay nada que hacer: la UI lo dice y muestra dónde está el archivo (`~/.config/gs-dot/token`).
- La clave viaja una vez en la URL (`#token=`): no la pegues en un chat ni la dejes en una captura de la barra de direcciones.

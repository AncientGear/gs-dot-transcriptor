# GS Dot · Transcriptor

![Arquitectura de GS Transcriptor](docs/architecture.png)

Un asistente que **escucha** (el audio del sistema o tu micrófono), **transcribe en tiempo real** lo que oyes y lo **traduce en vivo** entre inglés y español. Aparece como un panel flotante encima de lo que estés haciendo, igual que [Gentle Dot](https://github.com/Gentleman-Programming/gentle-dot): `Ctrl+Alt+Space` lo abre y lo esconde, y adentro tiene ▶ / ❚❚ / ■.

Sigue la misma idea que Gentle Dot: un daemon levanta el motor del agente (**Gentle Shell / Pi en modo RPC**) como proceso hijo y lo expone a la UI por WebSocket. El daemon corre **en tu máquina**, con tu propio home de Gentle Shell, así que traduce con cualquier modelo que uses en la terminal, **`claude-bridge` incluido**. El modelo se elige desde los ajustes del dot (⚙) y las cuentas del motor se pueden iniciar desde ahí mismo (**Cuentas**).

```
App de escritorio (Electron)              Daemon en el host (FastAPI)
┌──────────────────────────────┐  PCM   ┌─────────────────────────────────────────────────┐
│ Ctrl+Alt+Space · bandeja     │ 16 kHz │ Whisper en GPU (streaming de dos pasadas)        │
│ Panel siempre encima         │──WS───▶│   ├─▶ "partial" (texto vivo)                    │
│  Transcripción │ Traducción  │◀─JSON──│   └─▶ "segment" ─▶ gentle-shell --mode rpc      │
│  ⚙ modelo · fuente · idiomas │        │                    └─▶ "translation_delta"      │
└──────────────────────────────┘        └─────────────────────────────────────────────────┘
```

## Instalación

Un solo comando, sin root y sin clonar el repo:

```sh
curl -fsSL https://raw.githubusercontent.com/AncientGear/gs-dot-transcriptor/main/install.sh | sh
```

Copia la app en `${GS_TRANSCRIPTOR_HOME:-~/.local/share/gs-transcriptor}/app`, deja el enlace
`$GS_TRANSCRIPTOR_BIN_DIR/gs-transcriptor` (por defecto `~/.local/bin/gs-transcriptor`) y avisa si ese directorio no está
en `PATH`. Si ya existe un archivo que no es un enlace del instalador, no lo pisa.

Además:

- Instala Electron con `npm` en `app/desktop` (requiere Node.js 22 o posterior y `npm`; la salida va a
  `$GS_TRANSCRIPTOR_HOME/logs/npm-install.log` y un error en español si falta o falla).
- Si no encuentra `gentle-shell` en `PATH` ni en `~/.gentle-shell/bin`, instala el motor Pi local
  (`@earendil-works/pi-coding-agent` 1.8.0) en `$GS_TRANSCRIPTOR_HOME/engine/node_modules` y crea su home privado
  `engine/home` (`0700`). Si lo encuentra no instala motor: usa el tuyo.
- Crea la entrada del menú: en Linux
  `${XDG_DATA_HOME:-~/.local/share}/applications/gs-transcriptor.desktop` (`Name=GS Transcriptor`,
  `Exec=env GS_TRANSCRIPTOR_LAUNCHER=menu <enlace>`, `Icon=<app>/desktop/assets/gs-transcriptor.png`, sin terminal);
  en macOS `~/Applications/GS Transcriptor.app` (el lanzador guarda el `PATH` de la instalación). Si la entrada ya
  existe y no la creó el instalador, la deja y avisa.
- Termina indicando `gs-transcriptor` como siguiente paso.

Para correr desde el código fuente, con la app de escritorio incluida, seguí [Uso rápido](#uso-rápido).

### Requisitos

| Qué | Para qué |
| :-- | :-- |
| **Node.js 22+ y `npm`** | Instalar la app de escritorio (Electron); Node 22+ es requisito también del ayudante de Cuentas, y sin `gentle-shell` se usa además para instalar el motor Pi local. |
| **`python3` 3.10+** | Modo daemon: el lanzador crea `$GS_TRANSCRIPTOR_HOME/venv` e instala `backend/requirements.txt` la primera vez (más `requirements-gpu.txt` si Whisper usa GPU). |
| **Docker + Docker Compose v2** (`docker compose`, daemon corriendo) | Modo docker. La imagen es `ghcr.io/ancientgear/gs-dot` (tag `GS_TRANSCRIPTOR_IMAGE`, por defecto `latest`; con GPU `<tag>-gpu`): se descarga, no se compila. Usa `curl` para esperar `/health`. |
| **`gentle-shell` (opcional)** | Si está en `PATH` o en `~/.gentle-shell/bin`, el motor de traducción es `gentle-shell --` (tus cuentas y tu home, `claude-bridge` incluido) y el modo por defecto del asistente es `daemon`. Si no está, se instala el Pi local y las cuentas viven en `engine/home`. |
| **GPU NVIDIA (opcional, sólo Linux)** | Con `nvidia-smi -L` funcionando, `--gpu auto` la detecta y `--gpu on` la fuerza; en macOS `on` avisa y usa CPU. Sin GPU, Whisper corre en CPU. En modo docker la GPU necesita `nvidia-container-toolkit` y un runtime `nvidia` visible en `docker info`. |
| **Para descargar** | `git`, o `curl` + `tar` si no hay `git` (o `GS_TRANSCRIPTOR_SOURCE=<dir>` para instalar desde un checkout local). |

### Primer `gs-transcriptor`

`gs-transcriptor` es el único comando de uso diario. Al correrlo:

- **Sin configuración guardada** (y con terminal): abre el asistente, pregunta modo, GPU, puerto, idiomas de origen y
  destino, motor (sólo en modo daemon) y modelo de Whisper, valida cada respuesta, guarda `install.env` y arranca.
- **Sin configuración y sin terminal** (por ejemplo, lanzado desde un script): falla con el error en español que
  indica correr `--reconfigure`, sin guardar nada. Si se abrió desde la entrada del menú
  (`GS_TRANSCRIPTOR_LAUNCHER=menu`), en su lugar abre una terminal y corre `gs-transcriptor` adentro (Linux:
  `x-terminal-emulator -e`, `gnome-terminal --`, `konsole -e`, `xfce4-terminal -x` o `xterm -e`, el primero que
  exista; macOS: Terminal por `osascript` o `open -a Terminal`); si no hay terminal, imprime el error y además lo
  muestra con `notify-send`/`zenity` (o un diálogo de `osascript`) si están disponibles.
- **Con configuración guardada**: arranca directo según el modo guardado y abre la app de escritorio. Arrancar
  significa levantar el backend y abrir la app: en modo daemon, Electron arranca el daemon con el Python del venv;
  en modo docker, se hace `docker compose pull` y `up -d`, se espera `/health` y Electron se adjunta al contenedor.
  **Cerrar la app detiene el backend que arrancó** (el daemon que lanzó Electron, o el contenedor que levantó esa
  ejecución con `docker compose stop`, conservando volúmenes y configuración). Si ya había un daemon o contenedor
  corriendo, la app se le adjunta y no lo detiene al salir; una segunda instancia de la app enfoca la existente.

**Modo por defecto del asistente:** si encuentra `gentle-shell` → `daemon`; si no, con Docker instalado y corriendo
(`docker info`) → `docker`; si no → `daemon` con el Pi local. El asistente imprime una línea explicando la elección.
`--mode` la pisa.

Defaults del asistente: GPU `auto`; puerto `4318`; idioma de origen `auto`; idioma de destino `es`; motor
`gentle-shell --` si lo encuentra, si no el Pi local (`$GS_TRANSCRIPTOR_HOME/engine/node_modules/.bin/pi`), si no
`none`; modelo Whisper `small` cuando la GPU queda habilitada y `base` cuando no.

### Menú de aplicaciones

La entrada deja `GS_TRANSCRIPTOR_LAUNCHER=menu` en el entorno. Al lanzarla hace lo mismo que el comando pelado; la
primera vez, sin configuración y sin terminal, abre una terminal para el asistente como se describe arriba. Los
iconos viven en `desktop/assets/` (`gs-transcriptor.png` 256×256 para la ventana y la entrada del menú, `tray.png`
44 px usado a 22 px en la bandeja, más el SVG y las variantes 512/128); si faltan, se usa el punto rosa histórico.

### Reconfigurar (`gs-transcriptor --reconfigure`)

Sin flags y con terminal abre el mismo asistente; con flags no pregunta y guarda lo indicado (también acepta
`--flag=valor`). Valida todo antes de escribir `install.env`.

| Flag | Valores | Por defecto |
| :-- | :-- | :-- |
| `--mode` | `daemon`, `docker` | la regla de modo por defecto de arriba |
| `--gpu` | `auto`, `on`, `off` | `auto` |
| `--port` | entero 1–65535 | `4318` |
| `--source-lang` | `auto`, `en`, `es` | `auto` |
| `--target-lang` | `en`, `es` | `es` |
| `--engine` | comando del motor (`TRANSLATOR_CMD`); en Docker se guarda pero no se usa | `gentle-shell --` si está, si no el Pi local, si no `none` |
| `--whisper-model` | `tiny`, `base`, `small`, `medium` | `small` con GPU habilitada, `base` si no |

`--reconfigure` termina recordando que se abra la app con `gs-transcriptor`.

### Desinstalar y actualizar

| Comando | Qué hace |
| :-- | :-- |
| `gs-transcriptor --uninstall` | Se niega si la app de este install sigue abierta. Detiene y quita el backend del modo guardado (en daemon: un servicio systemd/launchd de v0.2.0 si quedó, el pid, venv, run y logs; en docker: `docker compose down --volumes`, compose y `docker/`), la entrada del menú y el lanzador de macOS, el motor Pi local (conserva `engine/home` con las cuentas), la app y el enlace de `gs-transcriptor` (sólo si es el que creó el instalador). Conserva la configuración: si hay terminal pregunta si borrar `gs-transcriptor` (y, en daemon, `gs-dot`), y si no, dice dónde vive la clave y que use `--purge`. |
| `gs-transcriptor --uninstall --purge` | Igual y además borra `${XDG_CONFIG_HOME:-~/.config}/gs-transcriptor` (incluida la config de Docker y su clave), `${XDG_CONFIG_HOME:-~/.config}/gs-dot` en modo daemon (`token` y `settings.json`, con la clave de acceso) y `$GS_TRANSCRIPTOR_HOME/engine` completo (incluido `engine/home` con las cuentas del motor local), sin preguntar. |
| `gs-transcriptor --update` | Con `.git` en la app: `git pull --ff-only`, reinstala Electron, el motor local si corresponde y la entrada del menú. Si se instaló desde un checkout local (`GS_TRANSCRIPTOR_SOURCE`), vuelve a correr ese `install.sh`; si no, descarga y corre `install.sh` de nuevo. Después pide abrir la app con `gs-transcriptor`. |
| `gs-transcriptor --help` / `-h` | Muestra el uso, las opciones y los flags de `--reconfigure`. |
| `gs-transcriptor --version` / `-V` | Muestra `gs-transcriptor <versión>`. |

`--uninstall` y `--update` no aceptan argumentos extra; un comando o flag desconocido termina con código 2 y el uso
en el error.

> **Actualizar desde v0.2.0:** los subcomandos `gs-transcriptor setup`, `start`, `stop`, `status`, `logs` y `config`
> fueron eliminados (ahora fallan con código 2 y el uso nuevo). Ya no se genera servicio systemd/launchd: el daemon lo
> arranca Electron con el venv y se detiene al cerrar la app. Para actualizar, volvé a correr la línea de instalación
> (actualiza en el lugar y conserva tu configuración). El primer `gs-transcriptor` después de actualizar detiene y quita
> el servicio systemd/launchd de la v0.2.0 si quedó (si no, seguiría ocupando el puerto con el daemon viejo y la app se
> negaría a conectarse); `--uninstall` también lo limpia.

### Abrir la UI

Normalmente no hay que hacer nada: la app de escritorio carga el panel del daemon sola. La UI también sirve en el
navegador; la clave de acceso está en `${XDG_CONFIG_HOME:-~/.config}/gs-dot/token` en modo daemon y en
`${XDG_CONFIG_HOME:-~/.config}/gs-transcriptor/docker/token` en modo Docker (archivos `0600`). En modo Docker, si la
salida es una terminal se imprime `http://127.0.0.1:<puerto>/#token=<clave>`; en un pipe o log se imprime sólo la URL
base y la ruta del archivo de la clave.

### Dónde queda todo

| Qué | Dónde |
| :-- | :-- |
| App | `$GS_TRANSCRIPTOR_HOME/app` (por defecto `~/.local/share/gs-transcriptor/app`) |
| Comando | `$GS_TRANSCRIPTOR_BIN_DIR/gs-transcriptor` (por defecto `~/.local/bin/gs-transcriptor`) |
| Venv del daemon | `$GS_TRANSCRIPTOR_HOME/venv` |
| Motor Pi local | `$GS_TRANSCRIPTOR_HOME/engine/node_modules`; su home privado `engine/home` (`0700`) |
| Logs de instalación | `$GS_TRANSCRIPTOR_HOME/logs/npm-install.log` y `engine-npm-install.log` |
| Log del daemon | `${XDG_CONFIG_HOME:-~/.config}/gs-dot-desktop/logs/daemon.log` (stdout/stderr del daemon que arranca Electron) |
| Entrada del menú | Linux `${XDG_DATA_HOME:-~/.local/share}/applications/gs-transcriptor.desktop`; macOS `~/Applications/GS Transcriptor.app` |
| Configuración | `${XDG_CONFIG_HOME:-~/.config}/gs-transcriptor`: `install.env`, `daemon.env` (`0600`); en Docker `docker/` (`0700`) con `token` |
| Datos del daemon | `${XDG_CONFIG_HOME:-~/.config}/gs-dot`: `token`, `settings.json` |
| Datos de la app de escritorio | `${XDG_CONFIG_HOME:-~/.config}/gs-dot-desktop/`: `settings.json`, `window-state.json`, `logs/daemon.log` |
| Compose (Docker) | `$GS_TRANSCRIPTOR_HOME/docker/compose.yaml`; volumen `gs-transcriptor-home`; bind de `${XDG_CONFIG_HOME:-~/.config}/gs-transcriptor/docker` |

### Variables de entorno de la instalación

| Variable | Por defecto | Qué hace |
| :-- | :-- | :-- |
| `GS_TRANSCRIPTOR_HOME` | `~/.local/share/gs-transcriptor` | Raíz de la instalación (app, venv, motor, logs, run, compose) |
| `GS_TRANSCRIPTOR_BIN_DIR` | `~/.local/bin` | Dónde queda el enlace `gs-transcriptor` y el lanzador de macOS |
| `GS_TRANSCRIPTOR_REPO` | `https://github.com/AncientGear/gs-dot-transcriptor` | Repo que clona o descarga el instalador |
| `GS_TRANSCRIPTOR_REF` | `main` | Rama, tag o ref a descargar |
| `GS_TRANSCRIPTOR_SOURCE` | — | Directorio local a copiar en vez de descargar (instalar desde un checkout) |
| `GS_TRANSCRIPTOR_IMAGE` | `latest` | Tag de `ghcr.io/ancientgear/gs-dot` en modo Docker; con GPU usa `<tag>-gpu` |
| `GS_TRANSCRIPTOR_SKIP_NPM` | — | `1`: omite la comprobación de Node/npm y la instalación de Electron y del motor Pi local (pruebas) |
| `GS_TRANSCRIPTOR_LAUNCHER` | — | La entrada del menú lo pone en `menu` para habilitar la terminal del primer arranque |
| `GS_TRANSCRIPTOR_HEALTH_TIMEOUT` | `180` | Segundos que espera el modo Docker a `/health`; en modo daemon la app espera 60 s |

Las variables del daemon (`GS_DOT_CONFIG_DIR`, `GS_DOT_ALLOWED_ORIGINS`, etc.) están en [Configuración](#configuración).

### Audio del sistema en macOS

La app usa captura de audio del sistema también en macOS (S3):

- **macOS 13 Ventura o posterior** (ScreenCaptureKit); en macOS 12 o anterior no hay loopback y el panel lo avisa.
- **macOS 15 o posterior:** `getDisplayMedia` usa el selector nativo (`useSystemPicker: true`); el handler de JS no se
  invoca y los handlers de permisos exigen el origen del daemon y una prueba fresca de la clave en cada concesión.
- **macOS 14.2+:** Chromium/Electron usa CoreAudio Tap, condicionado al permiso TCC **Grabación de audio del sistema**
  («System Audio Recording»); en macOS 13–14 se usa el handler propio con `audio: 'loopback'` sobre la pantalla
  principal. Límite conocido de Electron 45 en esa combinación: `electron/electron#52738` — la pista de loopback
  puede nacer `ended` sin muestras porque el sondeo TCC de CoreAudio Tap sólo corre desde el selector nativo.
- **Permiso:** Ajustes del Sistema → Privacidad y seguridad → Grabación de pantalla y audio del sistema (macOS 15+;
  antes «Grabación de pantalla» y/o «Grabación de audio del sistema»). Si se concede después de un intento fallido,
  reiniciá la app. Si la pista falta o nace `ended`, el panel muestra un mensaje en español con la versión mínima
  (macOS 13.0) y la ruta de Ajustes.
- **No verificado en una Mac real todavía:** esta máquina de desarrollo es Linux; el flujo macOS está cubierto por
  tests de política pero no se probó en hardware Apple.

### Límites conocidos de la instalación

- **Audio del sistema en Docker:** el contenedor no ve PipeWire; el micrófono llega por el navegador o por la app de
  escritorio del host.
- **Idiomas guardados pero todavía no aplicados:** `--source-lang`/`--target-lang` quedan en `install.env`, pero ni
  el daemon ni Docker los leen aún: la UI manda el par elegido en cada sesión y el daemon arranca con `source=auto`,
  `target=es` por defecto.
- **La imagen Docker se publica con un release:** el modo Docker hace `docker compose pull` de
  `ghcr.io/ancientgear/gs-dot`; la publica `.github/workflows/docker-publish.yml` al publicar un GitHub Release (tags
  `<versión>`, `latest`, `<versión>-gpu`, `latest-gpu`; también se dispara a mano con `workflow_dispatch`). Antes de
  eso el pull falla, y el paquete de GHCR tiene que hacerse público para que `pull` funcione sin login.
- **Docker no usa tu motor ni tus cuentas del host:** trae `pi` y el ayudante de Cuentas adentro; las cuentas se
  firman dentro del contenedor (⚙ → Cuentas) y la GPU sólo se adjunta en Linux.

## Uso rápido

```sh
scripts/gs-dot.sh
```

La primera vez crea `.venv`, instala las dependencias de Python (más las librerías CUDA si hay una GPU NVIDIA) y Electron. Después abre el dot. Las siguientes veces arranca directo.

1. El panel aparece apenas carga. Después, `Ctrl+Alt+Space` (o el ícono de la bandeja) lo oculta y lo vuelve a mostrar. El botón **⌄** del panel lo minimiza al dock: un clic en su ícono lo vuelve a abrir. Con `GS_DOT_START_HIDDEN=1` arranca oculto.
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

## Modo entrevista

Para entrevistas en vivo: **⚙ → Entrevista** activa el modo, elige el idioma de la respuesta (español o inglés),
el **modelo de la ayuda** y guarda tu **perfil o CV** (hasta 20 000 caracteres, en `settings.json`; nunca va a los
logs).

- **«Subir CV en PDF»** (hasta 10 MB y 30 páginas) completa el perfil: el dot extrae el texto del PDF y el modelo de la
  ayuda lo resume, sin teléfonos ni direcciones. Revisalo y tocá **«Guardar perfil»**; el PDF no se guarda. El texto
  del CV se envía al proveedor de ese modelo. Un PDF escaneado (sólo imágenes) o con contraseña no sirve: pegá el texto.
- Cada línea **final** de la transcripción va a un **motor propio para la ayuda** (Pi / Gentle Shell), separado del
  de traducción, con tu perfil y las últimas líneas de la conversación como contexto. El modelo contesta un JSON
  estricto que dice si es una pregunta.
- **«Modelo de la ayuda»** elige el modelo de ese segundo motor; por defecto **«Mismo que la traducción»** (se
  guarda como `assistModel` y se valida contra la lista de modelos del motor, igual que el de traducción). Se aplica
  en caliente si el motor de ayuda ya está levantado.
- El motor de ayuda arranca **perezosamente** cuando se activa el modo entrevista en alguna sesión, se comparte
  entre sesiones y se apaga cuando ninguna lo usa. Mientras está levantado cuesta ~150–200 MB de RAM extra (y otro
  proceso del motor); la traducción y la ayuda corren en paralelo, cada una con su proceso, así que una ayuda lenta
  no demora la traducción. Si el motor de ayuda no puede arrancar, la ayuda muestra un error con
  `scope:"assist"` y la traducción sigue funcionando.
- Si el modelo contesta que es una pregunta, la tercera columna **«Ayuda»** muestra la pregunta, de 3 a 5 puntos
  clave y un desplegable «Ver respuesta completa». Si no lo es, no aparece nada.
- **«Responder esto»** en cada línea pide la ayuda aunque el modelo no la haya tomado como pregunta.
- Las líneas que llegan mientras trabaja se agrupan en un solo pedido, así el atraso no crece.
- En un panel angosto (≤ 640 px) las tres columnas se apilan.

## Latencia

Medido con un discurso real en una GTX 1650 (Whisper `small`, `int8_float16`):

| | Detrás del audio |
| :-- | :-- |
| Primer texto parcial | ~1.5–2 s (una pasada necesita ~1 s de voz nueva) |
| Texto parcial mientras se habla | ~1.0–1.6 s |
| Línea confirmada | media ~2.3–2.7 s (peor caso ~3–5 s); ver abajo |
| Traducción completa (`opencode-go/claude-haiku-5-5`) | ~2.1 s (peor caso ~2.9 s) |
| Traducción completa (`claude-bridge/claude-haiku-5-5`) | ~3.5 s (peor caso ~4.1 s) |

"Pocos ms" no es físicamente alcanzable: una palabra tiene que oírse antes de transcribirse, y un LLM tarda cientos de ms en responder. Si se confirman varias líneas mientras el modelo está ocupado, se traducen juntas en un solo pedido, así nunca se acumula atraso. Sin GPU, Whisper corre en CPU (`int8`) y es más lento.

### Calidad de la transcripción (`scripts/bench_stream.py`)

El script reproduce la medición de punta a punta: arma dos clips fijos en `~/.cache/gs-dot-bench` (JFK en inglés y 8
llamadas de PolyAI/minds14 `es-ES`, 100.7 s), levanta **el daemon real** en un puerto propio y un `GS_DOT_CONFIG_DIR`
temporal, los manda por el WebSocket a **1×** como un audio en vivo y mide dos cosas de las líneas confirmadas: el
**WER** (minúsculas, sin puntuación, Levenshtein por palabra) y el **lag** (cuándo llegó la línea menos cuándo se había
escuchado su audio). Con `--offline` imprime además el WER de todo el archivo con el mismo modelo, como referencia.

```sh
.venv/bin/python scripts/bench_stream.py                 # small, los dos clips
.venv/bin/python scripts/bench_stream.py --offline       # + el WER offline de referencia
.venv/bin/python scripts/bench_stream.py --model medium --langs es --verbose
```

GTX 1650, `small`, `int8_float16` (EN = JFK, 11 s; ES = 8 clips MINDS-14, 100.7 s):

| | WER EN | WER ES | lag EN | lag ES |
| :-- | :-- | :-- | :-- | :-- |
| Offline (todo el archivo) | 0 % | 25.8 % | — | — |
| Streaming de una pasada (antes) | 27–36 % | 30.8 % | 1.2–1.8 s | 1.7–1.8 s |
| Streaming de dos pasadas (ahora) | **0 %** | **27.8 %** (26.8–33.8 % entre corridas) | 2.4–2.7 s | 2.3–3.2 s |

El lag es la media por línea confirmada; el peor caso medido es ~3.1 s en inglés y ~4.9 s en español (una línea
larga suma una pasada extra de ~0.5 s). Las referencias de MINDS-14 son transcripciones ruidosas de audio telefónico,
así que el WER absoluto importa menos que la comparación entre pipeline y offline; la varianza entre corridas viene de
una línea que el modelo alucina de vez en cuando. `medium` mejora el inglés offline pero **no** en streaming
(13.6 % EN / 35.4 % ES, ~5.7 s de lag): en esta GPU no llega a tiempo, por eso el modelo sigue siendo `small`.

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
| `MIN_PASS_AUDIO_S` | `1` | Voz nueva mínima para una pasada en vivo (menos que eso alucina; una pausa siempre se transcribe) |
| `MAX_WINDOW_S` | `15` | Ventana máxima antes de forzar la confirmación (y tope del audio que re-escucha la segunda pasada) |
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
- **Después de firmar** los motores se reinician cuando están ociosos (una traducción o ayuda en curso termina antes):
  el de traducción y, si está levantado, el de ayuda; se vuelve a listar `/api/models` y se reaplica el modelo guardado
  de cada uno (si no había ninguno, queda el que el motor elija).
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

## Docker (modo portable, opcional)

El contenedor **es dueño de su propio home y de sus cuentas**: no se monta ni se copia el `auth.json` del host. Se firma
**dentro** del dot (⚙ → Cuentas, con API key) y todo queda en un volumen.

```sh
scripts/gs-dot.sh docker up        # crea ./data/config (0700), compila y arranca; espera /health
scripts/gs-dot.sh docker open      # abre la app de escritorio conectada al contenedor
scripts/gs-dot.sh docker logs      # sigue los logs (nunca llevan la clave)
scripts/gs-dot.sh docker down      # detiene; el volumen y ./data se conservan
```

A mano es lo mismo, con el directorio ya creado (`mkdir -m 700 -p data/config`; si no existe, Compose se niega a
arrancar en vez de crearlo como root):

```sh
docker compose up -d --build                 # CPU
# http://127.0.0.1:4318/#token=$(cat data/config/token)
docker compose --profile gpu up -d --build gs-dot-gpu   # GPU (ver abajo)
docker compose down --volumes                # borra también home, cuentas y modelos
```

- **Imagen:** daemon + Whisper (CPU por defecto) + el motor Pi + el ayudante de Cuentas + la web, todo en un usuario sin
  privilegios (`app`, uid 1000 por defecto). El launcher compila con **tu** uid (`GS_DOT_UID`), así el directorio de
  configuración montado desde el host es escribible adentro.
- **El motor es `pi` a secas** (`TRANSLATOR_CMD=pi`), no `gentle-shell`: traducir es una llamada al modelo, y en un home
  vacío `pi` contesta el `get_state` del handshake RPC en ~0,3 s; el envoltorio `gentle-shell` tarda ~10 s y en el
  primer arranque intenta instalar sus paquetes companion dentro del prefijo global de npm, que falla con `EACCES`
  porque el contenedor no es root. Su home es `GS_DOT_ENGINE_HOME=/home/app/.gentle-shell/agent`.
- **Qué persiste:** el volumen `gs-dot-home` → home del motor (`auth.json`, `models.json`), modelos de Whisper y caché
  de Hugging Face; y un **bind mount** `${GS_DOT_DATA_DIR:-./data}/config` → `/home/app/.config/gs-dot` con la clave de
  acceso (`token`, `0600`) y `settings.json`, en un directorio `0700` **tuyo** (tu uid, que el launcher pasa como `GS_DOT_UID`): es lo que la app de
  escritorio lee para adjuntarse. Ninguno de los dos lleva credenciales a la imagen (`.dockerignore` excluye `data/`).
- **Puerto:** se publica sólo en `127.0.0.1` (`GS_DOT_PUBLISHED_PORT`, por defecto `4318`), porque el navegador sólo da
  micrófono y captura de pantalla en un contexto seguro y `localhost` lo es. Dentro el daemon escucha en `0.0.0.0`
  (`GS_DOT_HOST`). Si cambiás el puerto publicado, ese origen tiene que estar en la lista: el launcher lo agrega solo;
  a mano, poné `GS_DOT_ALLOWED_ORIGINS=http://127.0.0.1:<puerto>`.
- **Remoto/HTTPS:** terminá TLS en tu proxy y agregá el origen público a `GS_DOT_ALLOWED_ORIGINS` (por ejemplo
  `https://gs-dot.example.com`, lista JSON o separada por comas); publicá el puerto en 127.0.0.1 y dejá que el proxy
  hable con él. La clave **nunca** entra en los logs del contenedor: la imagen fija `GS_DOT_VPS=1` y el daemon además
  detecta Docker, así que sólo registra la ruta del archivo; la URL con `#token=` la imprime el launcher en **tu**
  terminal.
- **Cuentas dentro del contenedor:** el ayudante de Cuentas usa el SDK de Pi que ya está en la imagen
  (`GS_DOT_PI_SDK=/usr/local/lib/node_modules/@earendil-works/pi-coding-agent`, la misma versión que envuelve
  `gentle-shell`), así que no hace falta `npm install` ni un segundo `node_modules`.
- **Claude:** sólo con una **API key de Anthropic**; su OAuth de suscripción no se ofrece desde el dot (igual que en
  Gentle Dot). `claude-bridge` **no** funciona en Docker: necesita Claude Code y tu login del host, así que eso es modo
  host (`scripts/gs-dot.sh`).
- **GPU (opcional):** el perfil `gpu` usa la misma imagen más las librerías CUDA de pip (`nvidia-cublas-cu12`,
  `nvidia-cudnn-cu12`) y `gpus: all`, con `WHISPER_DEVICE=cuda`. Requiere drivers NVIDIA y
  [nvidia-container-toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
  en el host (`docker info` tiene que listar un runtime `nvidia`). Corré **uno de los dos**: publican el mismo puerto y
  comparten el mismo volumen.
- **Audio del sistema:** en Docker no existe (el contenedor no ve tu PipeWire). El micrófono llega por el navegador o
  por la app de escritorio del host.
- **App de escritorio:** puede adjuntarse al contenedor (nunca arranca un daemon propio en ese modo): ver
  [desktop/README.md](desktop/README.md).

## Desarrollo

```sh
scripts/gs-dot.sh setup
.venv/bin/pip install -r backend/requirements-dev.txt
cd backend && ../.venv/bin/pytest -q       # 178 tests: streaming, sesión, ajustes, API, clave de acceso, Cuentas y RPC con un Pi falso

cd ../auth-helper && npm install && node --test   # 14 tests del ayudante de Cuentas (ModelRuntime falso, sin red)

# benchmark: WER y lag de las líneas confirmadas contra el daemon real, a 1x
.venv/bin/python scripts/bench_stream.py --offline

# prueba E2E: manda un audio al WebSocket a velocidad real y mide la latencia
ffmpeg -i voz.wav -ac 1 -ar 16000 -f s16le /tmp/voz.pcm
../.venv/bin/python ../scripts/ws_smoke.py /tmp/voz.pcm --target es --realtime   # lee la clave del archivo
../.venv/bin/python ../scripts/ws_smoke.py /tmp/voz.pcm --token <clave>          # o se la pasás

cd ../desktop && node --test               # 33 tests: clave/prueba HMAC, política de permisos y settings
cd ../desktop && GS_DOT_SELFTEST=1 npm start   # autoprueba de la app de escritorio
```

## Cómo funciona

- **Captura:** el `AudioWorklet` mezcla a mono, baja a 16 kHz, convierte a PCM16 y envía bloques de ~100 ms.
- **Transcripción en streaming, dos pasadas (`backend/app/session.py`, `backend/app/streaming.py`):** mientras se habla, cada ~1 s de voz nueva se re-transcribe la ventana sin confirmar con el texto ya confirmado como contexto; las palabras que coinciden en dos hipótesis seguidas se dan por estables (LocalAgreement-2) y el resto es el **parcial** atenuado. Cuando la línea se cierra (puntuación, pausa, pausar/detener o tope de ventana de 15 s), su audio completo —de la primera a la última palabra, con un pequeño margen y sin invadir la línea vecina— se transcribe **una vez más** con `beam_size=5`, `temperature=0`, el idioma de la línea y las dos líneas anteriores como `initial_prompt`: ese texto es el `segment` definitivo y lo único que ve el traductor. El parcial sigue saliendo de la primera pasada, así que el panel no espera: apenas la línea se cierra se muestra como `provisional` (texto de la primera pasada, un poco atenuado) y la pasada final corre en su propia cola, sin frenar la transcripción en vivo; cuando termina, el `segment` reemplaza esa línea en el lugar.
- **Anti-alucinación (`backend/app/streaming.py`, `backend/app/stt/base.py`):** no se manda una pasada en vivo con menos de ~1 s de voz nueva (`MIN_PASS_AUDIO_S`); se descartan los pasajes que Whisper marca como sin voz, con `avg_logprob` muy bajo o con `compression_ratio` alto; y se filtran los patrones típicos de basura (una palabra deletreada «A -S -P -L», una línea entera en mayúsculas que la segunda pasada no confirma, o una frase repetida en bucle). El VAD sólo aprende el ruido de fondo en las pausas reales: así no se ensordece a mitad de una frase, que era lo que cortaba las últimas palabras.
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
| `{"type":"config","targetLang":"en","sourceLang":"es"}` | Cambia de idioma en caliente; también acepta `interview: true|false` y `answerLang: "es"|"en"` (modo entrevista) |
| `{"type":"assist","id":3}` | Modo entrevista: pide ayuda para esa línea aunque no parezca una pregunta («Responder esto») |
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
| `provisional` | `{id, text, lang, start, end}`: línea recién cerrada con el texto de la primera pasada, sin traducir; el `segment` con el mismo id la reemplaza |
| `segment` | `{id, text, lang, start, end}`: línea confirmada (texto de la pasada final) |
| `translation_delta` / `translation` | `{ids, id, delta}` / `{ids, id, text, targetLang, skipped?}`; `ids` lista las líneas agrupadas |
| `assist_pending` / `assist` / `assist_skip` | Modo entrevista: `{id}` mientras se arma la ayuda; `{id, question, points, answer, lang, forced}` si es una pregunta (o se forzó); `{id}` si no lo es. Fallos: `error` con `scope:"assist"` |
| `settings` | `{translatorModel, assistModel, profile, answerLang}` cuando cambian los ajustes |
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
| `GET /api/status` | Estado de los motores `stt`, `translator` y `assist` (este último `idle` si no se levantó), modelo actual y `modelError` de cada uno |
| `GET /api/models` | `{current, models:[{provider,id,name,...}]}` |
| `POST /api/profile/pdf` | Cuerpo: el PDF. Responde `{profile}` con el perfil que armó el modelo de la ayuda, sin guardarlo. 400 si no se puede leer, 413 si supera 10 MB, 502 si falla el motor |
| `GET` / `PUT /api/settings` | `{translatorModel, assistModel, profile, answerLang}`; `assistModel` vacío o `null` = mismo que la traducción. Un modelo que no está disponible o una clave desconocida devuelven 400 y no se guarda nada |

## Limitaciones conocidas

- Traducir necesita conexión (usa tus cuentas). Transcribir funciona offline.
- El selector de modelos lista todo lo que conoce el motor, incluidos proveedores en los que no tenés sesión. Esos fallan al traducir, el error se ve en el panel y se arreglan desde **Cuentas**.
- Cambiar de modelo mientras se traduce espera a que termine la traducción en curso (hasta `TRANSLATOR_TIMEOUT_S`).
- El audio del sistema en Linux sigue al dispositivo de salida que estaba por defecto al abrir la app. Si cambiás de salida, reabrí la app.
- Sin clave de acceso no hay nada que hacer: la UI lo dice y muestra dónde está el archivo (`~/.config/gs-dot/token`).
- La clave viaja una vez en la URL (`#token=`): no la pegues en un chat ni la dejes en una captura de la barra de direcciones.

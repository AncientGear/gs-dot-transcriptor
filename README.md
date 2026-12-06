# GS Dot · Transcriptor

Un asistente que **escucha** (tu micrófono o el audio de una pestaña/pantalla), **transcribe** lo que oyes y lo **traduce en vivo** entre inglés y español. Muestra las dos columnas en un panel de subtítulos. Lo controlas con ▶ / ❚❚ / ■.

Toma la idea de [Gentle Dot](https://github.com/Gentleman-Programming/gentle-dot): un servicio que corre en Docker, levanta el motor del agente (**Gentle Shell / Pi en modo RPC**) como proceso hijo y expone todo a una UI web por WebSocket. Para traducir reutiliza los modelos y las cuentas que ya tienes configurados en Gentle Shell.

```
Navegador                                   Contenedor (FastAPI)
┌───────────────────────────┐   PCM16     ┌──────────────────────────────────────────────┐
│ getUserMedia / getDisplay │──16 kHz────▶│ Segmentador (pausas) ─▶ STT (faster-whisper) │
│ AudioWorklet → 16 kHz     │   WS /ws    │                          │                   │
│                           │◀────JSON────│ "segment" ◀──────────────┘                   │
│ Panel: Transcripción │ ES │             │ "translation_delta" ◀─ gentle-shell --mode rpc│
└───────────────────────────┘             └──────────────────────────────────────────────┘
```

## Uso rápido (Docker)

```sh
PI_AUTH_FILE=~/.gentle-shell/agent/auth.json docker compose up -d --build
# abre http://localhost:4318
```

1. Elige la fuente:
   - **Pestaña o sistema:** el navegador te pide qué compartir. Marca **«Compartir audio»**. En Linux funciona mejor compartiendo una *pestaña* de Chrome.
   - **Micrófono.**
2. Elige el idioma que se habla (o «Detectar») y a qué idioma traducir. El botón ⇄ los intercambia.
3. **▶ Escuchar.** Se abre el panel de subtítulos con la transcripción a la izquierda y la traducción a la derecha, que se va escribiendo en streaming.
   - **❚❚ Pausa:** termina la frase en curso y deja de escuchar. **▶** retoma.
   - **■ Detener:** suelta el micrófono o la pestaña, termina de procesar lo que ya se oyó y vuelve a reposo.
   - **⧉** (Chrome/Edge): saca el panel a una ventana flotante *Picture-in-Picture*, siempre encima, para leerlo sobre la reunión o el video.
   - **⎘** copia todo, **⌫** limpia. Atajos: `Espacio` = escuchar/pausar, `S` = detener.

La primera vez el contenedor descarga el modelo de Whisper al volumen `gs-dot-home`; el chip «transcripción» se pone verde cuando está listo.

### Tus cuentas dentro del contenedor

El contenedor monta tu `auth.json` **solo lectura** y lo copia a su propio home, de modo que Pi refresca los tokens OAuth ahí y nunca escribe en tu archivo. Si el archivo del host es más nuevo, reemplaza la copia del contenedor.

> ⚠️ `claude-bridge` **no funciona dentro del contenedor**: depende de una extensión y de un CLI del host. Usa un proveedor que viva en `auth.json` (OAuth o API key), por ejemplo `openai-codex/…` u `opencode-go/…`. Para ver la lista: `gentle-shell -- --list-models`.

## Configuración

Cada variable tiene un valor por defecto en `compose.yaml`. Puedes sobreescribirlas en tu shell o en un archivo `.env` junto a `compose.yaml`, que compose lee solo.

| Variable | Por defecto | Qué hace |
| :-- | :-- | :-- |
| `PI_AUTH_FILE` | — (obligatoria) | Ruta a tu `auth.json` (Gentle Shell: `~/.gentle-shell/agent/auth.json`; Pi: `~/.pi/agent/auth.json`) |
| `TRANSLATOR` | `pi` | `pi` traduce con Gentle Shell; `none` solo transcribe |
| `TRANSLATOR_MODEL` | `openai-codex/gpt-5.6-luna` | Modelo en formato `proveedor/id` |
| `TRANSLATOR_CMD` | `gentle-shell --` | Comando del motor (también sirve `pi`) |
| `TRANSLATOR_TIMEOUT_S` | `45` | Tiempo máximo por frase; si se pasa, aborta y sigue |
| `TRANSLATOR_RESET_EVERY` | `25` | Cada N frases abre una sesión nueva para que el costo no crezca |
| `STT_PROVIDER` | `local` | `local` (faster-whisper, offline) u `openai` |
| `WHISPER_MODEL` | `small` | `tiny`, `base`, `small`, `medium`, `large-v3`, `distil-large-v3` |
| `WHISPER_DEVICE` | `cpu` | `cpu`, `cuda` o `auto` (si CUDA falla, cae a CPU) |
| `OPENAI_API_KEY` / `OPENAI_STT_MODEL` | — / `gpt-4o-transcribe` | Solo con `STT_PROVIDER=openai` |
| `MIN_SILENCE_MS` | `600` | Silencio que cierra una frase |
| `MAX_SEGMENT_S` | `12` | Corte máximo si nadie hace pausa |
| `GS_DOT_PUBLISHED_PORT` | `4318` | Puerto en `127.0.0.1` |

## Desarrollo sin Docker

Usa tu `gentle-shell` local, con tu modelo por defecto, `claude-bridge` incluido.

```sh
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt
cd backend
../.venv/bin/python -m app.main          # http://127.0.0.1:4318
../.venv/bin/pytest -q                   # tests: segmentador, sesión, RPC con un Pi falso

# prueba E2E: manda un audio al WebSocket y muestra segmentos y traducciones
ffmpeg -i voz.wav -ac 1 -ar 16000 -f s16le /tmp/voz.pcm
../.venv/bin/python ../scripts/ws_smoke.py /tmp/voz.pcm --target es
```

## Cómo funciona

- **Captura (navegador):** `getUserMedia` (micrófono) o `getDisplayMedia` (pestaña/pantalla; se descarta el video). Un `AudioWorklet` mezcla a mono, baja a 16 kHz, convierte a PCM16 y envía bloques de ~100 ms por el WebSocket.
- **Segmentación (`backend/app/segmenter.py`):** detecta la voz por energía, con un piso de ruido adaptativo. Corta cada frase en las pausas o a los 12 s y guarda 150 ms previos para no perder la primera sílaba. Descarta los fragmentos casi sin voz, donde Whisper tiende a alucinar.
- **STT (`backend/app/stt/`):** faster-whisper con `vad_filter`, o la API de OpenAI. Se elige con `STT_PROVIDER`.
- **Traducción (`backend/app/translate/pi_rpc.py`):** un proceso `gentle-shell -- --mode rpc --no-session --no-tools --no-skills --no-context-files --thinking off` que vive todo el tiempo y recibe un system prompt de intérprete. Cada frase sale como un `prompt` JSONL; los `text_delta` se reenvían al navegador y `agent_settled` cierra la frase. Las dos frases anteriores viajan como contexto, que no se traduce. Si el proceso se cae, se reinicia en la frase siguiente; si una frase se pasa del tiempo, se manda `abort`.
- **Sesión (`backend/app/session.py`):** máquina de estados `idle → listening ⇄ paused → stopping → idle`. La transcripción y la traducción corren en workers separados, así que un modelo lento no frena la transcripción. Si la frase ya está en el idioma de destino, no se llama al modelo.

### Protocolo WebSocket (`/ws`)

| Cliente → servidor | |
| :-- | :-- |
| binario | PCM16 LE, mono, 16 kHz |
| `{"type":"start","targetLang":"es","sourceLang":"auto"}` | ▶ |
| `{"type":"pause"}` / `{"type":"resume"}` / `{"type":"stop"}` | ❚❚ / ▶ / ■ |
| `{"type":"config","targetLang":"en","sourceLang":"es"}` | Cambia de idioma en caliente; aplica a las frases siguientes |

| Servidor → cliente | |
| :-- | :-- |
| `hello` | Estado de los motores |
| `state` | `idle`, `listening`, `paused`, `stopping` |
| `segment` | `{id, text, lang, start, end}` |
| `translation_delta` / `translation` | `{id, delta}` / `{id, text, targetLang, skipped?}` |
| `error` | `{scope: "stt" \| "translate", message, id?}` |

## Limitaciones conocidas

- Para traducir hay que estar conectado: el modelo responde con tus cuentas. La transcripción local funciona offline.
- La traducción va frase por frase y en serie (entre 1.5 y 3 s por frase con un modelo rápido). Si alguien habla muy rápido, la columna de traducción puede quedar unos segundos atrás de la transcripción.
- El audio del *sistema completo* depende del navegador y del sistema operativo. En Linux lo más fiable es compartir una pestaña de Chrome.
- La imagen usa CPU. Para GPU NVIDIA hace falta una imagen base con CUDA y cuDNN, más `gpus: all` en compose. Eso todavía no está incluido.
- No tiene autenticación: está pensado para `localhost`. Si lo expones, ponlo detrás de un proxy HTTPS con login, como hace Gentle Dot con Caddy.

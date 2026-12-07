# Ayudante de Cuentas (sign-in helper)

Proceso Node pequeño que el daemon levanta para **firmar cuentas en el `auth.json` del motor** (S3). Pi en modo RPC
no tiene comando de login (`/login` es sólo de la terminal), así que el dot usa el mismo camino que Gentle Dot: el SDK
de Pi, `ModelRuntime.create({authPath, modelsPath}).login(...)`, y reenvía al panel los enlaces, códigos y preguntas.

## Por qué está fuera del daemon

El daemon es Python y el SDK es Node. En vez de reimplementar el formato de `auth.json`, su bloqueo entre procesos
(`proper-lockfile`) y el modo `0600`, el ayudante usa exactamente la misma librería que el motor, así que el archivo que
escribe es el que el motor lee.

## Versión del SDK

`package.json` fija `@earendil-works/pi-coding-agent` en la **misma versión exacta** que trae el Gentle Shell instalado
(hoy `gentle-shell 5.1.0` → `1.8.0`). Para confirmarlo:

```sh
gentle-shell --version --json        # {"gentleShell":…,"pi":"1.8.0","home":{…}}
node -e "console.log(require('<gentle-pi>/node_modules/@earendil-works/pi-coding-agent/package.json').version)"
```

Al actualizar Gentle Shell, actualizá el pin y volvé a correr los tests.

## Instalación

```sh
cd auth-helper && npm install      # crea node_modules (ignorado por git)
npm test                           # node --test, con un ModelRuntime falso y sin red
```

Si no querés instalar nada acá, apuntá `GS_DOT_PI_SDK` (o `--sdk`) a un paquete `@earendil-works/pi-coding-agent`
que ya esté en el disco: acepta una ruta a la carpeta del paquete o un specifier de módulo.

## Protocolo (JSONL por stdin/stdout)

```sh
node src/cli.js --auth-path <motor>/auth.json --models-path <motor>/models.json \
                [--sdk <spec|ruta>] [--fake-runtime <módulo>] [--version]
```

| Comando (stdin) | |
| :-- | :-- |
| `{"cmd":"list"}` | `{"type":"providers","providers":[…]}` y después `done` |
| `{"cmd":"login","providerId":"x","method":"oauth"\|"api_key"}` | eventos… y `done` |
| `{"cmd":"answer","id":1,"value":"…"}` | responde el `prompt` con ese id (una sola vez) |
| `{"cmd":"logout","providerId":"x"}` | borra la credencial guardada y `done` |
| `{"cmd":"cancel"}` | aborta el login en curso y `done` con `error:"cancelado"` |

| Evento (stdout) | |
| :-- | :-- |
| `{"type":"providers","providers":[{"id","name","methods":["oauth","api_key"],"connected","source?","type?","unsupported?":{…}}]}` | nunca incluye secretos |
| `{"type":"auth_url","url","instructions"?}` | enlace de autorización |
| `{"type":"device_code","code","url"}` | código de dispositivo |
| `{"type":"prompt","id","message","secret":bool,"input":"text"\|"password"\|"select"\|"code","options"?}` | pregunta al usuario |
| `{"type":"progress","message"}` | avance o información |
| `{"type":"done","ok":true\|false,"error"?}` | último evento de cada comando |

Reglas:

- El proceso **termina después del `done`** de cada comando; el daemon levanta uno por operación.
- Un `answer` se reenvía al SDK y **no se imprime ni se registra** en ningún lado (ni siquiera si no es secreto).
- `anthropic` + `oauth` se rechaza con `Usá una API key de Anthropic` (`UNSUPPORTED_METHODS` en `src/helper.js`),
  igual que en Gentle Dot: la suscripción de Claude no se puede obtener desde acá.
- `--fake-runtime` existe sólo para los tests: reemplaza al SDK por un módulo que exporta `createModelRuntime`.

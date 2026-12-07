#!/usr/bin/env node
// GS Dot sign-in helper: JSONL commands on stdin, JSONL events on stdout.
//
//   node src/cli.js --auth-path <engine>/auth.json --models-path <engine>/models.json \
//                   [--sdk <spec|path>] [--fake-runtime <module>]
//
// Commands: {"cmd":"list"} | {"cmd":"login","providerId":…,"method":"oauth"|"api_key"}
//           {"cmd":"answer","id":1,"value":"…"} | {"cmd":"logout","providerId":…}
//           {"cmd":"cancel"}
// Events:   {"type":"providers","providers":[…]} before a list's done,
//           {"type":"auth_url"|"device_code"|"prompt"|"progress"} during a login,
//           {"type":"done","ok":true|false,"error"?:string} last.
//
// The process exits after a command's done. Answers and tokens are never
// echoed: the value of a prompt only travels towards the SDK.

import { createInterface } from "node:readline";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

import { createLoginSession, listProviders, logout } from "./helper.js";
import { PINNED_SDK_VERSION, SDK_ENV, loadSdk, sdkIsUsable } from "./sdk.js";

const VERSION = "1.0.0";

const USAGE = `uso: node src/cli.js --auth-path <auth.json> --models-path <models.json> [opciones]

  --auth-path <ruta>       auth.json del home del motor (obligatorio)
  --models-path <ruta>     models.json del mismo home (obligatorio)
  --sdk <spec|ruta>        paquete @earendil-works/pi-coding-agent (o ${SDK_ENV})
  --fake-runtime <módulo>  módulo que exporta createModelRuntime (solo pruebas)
  --version                versión del ayudante y del SDK esperado
  --help                   este texto

Habla JSONL por stdin/stdout; ver el comentario de cabecera del archivo.
`;

function parseArgv(argv) {
  const options = { authPath: "", modelsPath: "", sdk: "", fakeRuntime: "", help: false, version: false };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    const next = () => {
      index += 1;
      if (index >= argv.length) throw new Error(`falta el valor de ${arg}`);
      return argv[index];
    };
    switch (arg) {
      case "--auth-path":
        options.authPath = next();
        break;
      case "--models-path":
        options.modelsPath = next();
        break;
      case "--sdk":
        options.sdk = next();
        break;
      case "--fake-runtime":
        options.fakeRuntime = next();
        break;
      case "--version":
      case "-v":
        options.version = true;
        break;
      case "--help":
      case "-h":
        options.help = true;
        break;
      default:
        throw new Error(`opción desconocida: ${arg}`);
    }
  }
  return options;
}

function emit(event) {
  process.stdout.write(`${JSON.stringify(event)}\n`);
}

function message(error) {
  return error instanceof Error ? error.message : String(error);
}

async function createRuntime(options) {
  if (options.fakeRuntime) {
    const module = await import(pathToFileURL(resolve(options.fakeRuntime)).href);
    return module.createModelRuntime({ authPath: options.authPath, modelsPath: options.modelsPath });
  }
  const sdk = await loadSdk({ sdk: options.sdk });
  if (!sdkIsUsable(sdk)) {
    throw new Error(
      `el SDK de Pi cargado no expone ModelRuntime.create (se esperaba @earendil-works/pi-coding-agent ${PINNED_SDK_VERSION})`,
    );
  }
  return sdk.ModelRuntime.create({ authPath: options.authPath, modelsPath: options.modelsPath });
}

async function run(runtime) {
  const rl = createInterface({ input: process.stdin, crlfDelay: Infinity });
  let settle;
  const finished = new Promise((done) => {
    settle = done;
  });
  let login = null;
  let cancelled = false;

  const done = (ok, error, code = 0) => {
    const event = { type: "done", ok };
    if (error) event.error = message(error);
    emit(event);
    settle(code);
  };

  const handle = async (raw) => {
    let command;
    try {
      command = JSON.parse(raw);
    } catch {
      done(false, "comando inválido", 1);
      return;
    }
    switch (command?.cmd) {
      case "list":
        try {
          emit({ type: "providers", providers: await listProviders(runtime) });
          done(true);
        } catch (error) {
          done(false, error, 1);
        }
        return;
      case "login": {
        if (login) {
          done(false, "ya hay un inicio de sesión en curso");
          return;
        }
        login = createLoginSession(runtime, command, { emit });
        if (login.error) {
          done(false, login.error);
          return;
        }
        const result = await login.done;
        done(result.ok, cancelled ? "cancelado" : result.error);
        return;
      }
      case "answer":
        if (!login) {
          done(false, "no hay un inicio de sesión en curso");
          return;
        }
        try {
          login.answer(command.id, command.value);
        } catch (error) {
          emit({ type: "progress", message: message(error) });
        }
        return;
      case "cancel":
        cancelled = true;
        login?.cancel();
        return;
      case "logout":
        try {
          await logout(runtime, command.providerId);
          done(true);
        } catch (error) {
          done(false, error);
        }
        return;
      default:
        done(false, `comando desconocido: ${command?.cmd}`, 1);
    }
  };

  rl.on("line", (line) => {
    if (!line.trim()) return;
    void handle(line.trim());
  });
  rl.on("close", () => settle(0));

  const code = await finished;
  rl.close();
  return code;
}

async function main() {
  let options;
  try {
    options = parseArgv(process.argv.slice(2));
  } catch (error) {
    process.stderr.write(`gs-dot-auth: ${message(error)}\n${USAGE}`);
    return 2;
  }
  if (options.help) {
    process.stdout.write(USAGE);
    return 0;
  }
  if (options.version) {
    process.stdout.write(`gs-dot-auth-helper ${VERSION} (pi-coding-agent ${PINNED_SDK_VERSION})\n`);
    return 0;
  }
  if (!options.authPath || !options.modelsPath) {
    process.stderr.write("gs-dot-auth: --auth-path y --models-path son obligatorios\n");
    emit({ type: "done", ok: false, error: "--auth-path y --models-path son obligatorios" });
    return 2;
  }
  let runtime;
  try {
    runtime = await createRuntime(options);
  } catch (error) {
    emit({ type: "done", ok: false, error: message(error) });
    return 1;
  }
  return run(runtime);
}

process.exitCode = await main();

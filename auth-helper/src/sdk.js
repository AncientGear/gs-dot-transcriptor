// Resolving the Pi SDK the helper drives.
//
// The version is pinned in package.json to the one the installed Gentle Shell
// bundles (gentle-shell 5.1.0 -> @earendil-works/pi-coding-agent 1.8.0), so the
// auth.json we write is exactly the file the RPC engine reads. Resolution order:
//
//   1. `--sdk <spec|path>` (the daemon passes GS_DOT_PI_SDK when set),
//   2. the same value from the environment,
//   3. plain `@earendil-works/pi-coding-agent` from this package's node_modules.

import { readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

export const PINNED_SDK_VERSION = "1.8.0";
export const SDK_ENV = "GS_DOT_PI_SDK";
const PACKAGE = "@earendil-works/pi-coding-agent";

/** Where the package a directory path points at actually starts (index.js, or its package.json). */
function entryOfDirectory(directory) {
  try {
    const manifest = JSON.parse(readFileSync(join(directory, "package.json"), "utf-8"));
    const exported = manifest?.exports?.["."];
    const entry =
      (typeof exported === "string" ? exported : exported?.import || exported?.default) ||
      manifest?.module ||
      manifest?.main;
    if (typeof entry === "string" && entry) return join(directory, entry);
  } catch {
    /* not a package: fall through to index.js */
  }
  return join(directory, "index.js");
}

function toImportTarget(spec) {
  if (!spec.startsWith("/") && !spec.startsWith(".")) return spec;
  const absolute = resolve(spec);
  try {
    if (statSync(absolute).isDirectory()) return pathToFileURL(entryOfDirectory(absolute)).href;
  } catch {
    /* not a directory: import it as given and let Node explain what is missing */
  }
  return pathToFileURL(absolute).href;
}

export async function loadSdk({ sdk = "", env = process.env } = {}) {
  const spec = sdk || env[SDK_ENV] || PACKAGE;
  try {
    return await import(toImportTarget(spec));
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    throw new Error(
      `no pude cargar el SDK de Pi (${spec}): ${reason}. ` +
        `Instalá las dependencias del ayudante (cd auth-helper && npm install) o apuntá ${SDK_ENV} al paquete @earendil-works/pi-coding-agent ${PINNED_SDK_VERSION}.`,
    );
  }
}

/** True when the loaded SDK still exposes what this helper needs. */
export function sdkIsUsable(sdk) {
  return typeof sdk?.ModelRuntime?.create === "function";
}

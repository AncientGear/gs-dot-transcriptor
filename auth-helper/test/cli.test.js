// Helper tests: the real CLI process, a fake ModelRuntime, no network.
//
// Each case runs `node src/cli.js` with --fake-runtime and speaks the JSONL
// protocol exactly like the daemon does, so what is verified is the protocol
// the daemon depends on (and that no secret is ever printed).

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import { after, describe, it } from "node:test";

const HERE = dirname(fileURLToPath(import.meta.url));
const CLI = join(HERE, "..", "src", "cli.js");
const FAKE = join(HERE, "..", "fixtures", "fake-runtime.mjs");
const TYPED_KEY = "sk-typed-by-the-user-4f7c1a";
const running = new Set();

class Helper {
  constructor() {
    this.dir = mkdtempSync(join(tmpdir(), "gs-dot-auth-"));
    this.authPath = join(this.dir, "auth.json");
    this.modelsPath = join(this.dir, "models.json");
    this.raw = "";
    this.stderr = "";
    this.events = [];
    this.waiters = [];
    this.closed = false;
    this.child = spawn(
      process.execPath,
      [CLI, "--auth-path", this.authPath, "--models-path", this.modelsPath, "--fake-runtime", FAKE],
      { stdio: ["pipe", "pipe", "pipe"] },
    );
    running.add(this);
    this.child.stdout.setEncoding("utf8");
    this.child.stderr.setEncoding("utf8");
    let buffer = "";
    this.child.stdout.on("data", (chunk) => {
      this.raw += chunk;
      buffer += chunk;
      let index = buffer.indexOf("\n");
      while (index >= 0) {
        const line = buffer.slice(0, index);
        buffer = buffer.slice(index + 1);
        if (line.trim()) this.#push(JSON.parse(line));
        index = buffer.indexOf("\n");
      }
    });
    this.child.stderr.on("data", (chunk) => {
      this.stderr += chunk;
    });
    this.exited = new Promise((resolve) =>
      this.child.on("exit", (code) => {
        this.closed = true;
        resolve(code);
      }),
    );
  }

  #push(event) {
    const waiter = this.waiters.shift();
    if (waiter) waiter(event);
    else this.events.push(event);
  }

  send(command) {
    this.child.stdin.write(`${JSON.stringify(command)}\n`);
  }

  next(timeoutMs = 8000) {
    if (this.events.length) return Promise.resolve(this.events.shift());
    return new Promise((resolve, reject) => {
      const timer = setTimeout(
        () => reject(new Error(`timeout esperando un evento (stderr: ${this.stderr})`)),
        timeoutMs,
      );
      this.waiters.push((event) => {
        clearTimeout(timer);
        resolve(event);
      });
    });
  }

  async until(type) {
    const seen = [];
    for (;;) {
      const event = await this.next();
      seen.push(event);
      if (event.type === type) return { event, seen };
    }
  }

  async done() {
    return (await this.until("done")).event;
  }

  readAuth() {
    try {
      return JSON.parse(readFileSync(this.authPath, "utf-8"));
    } catch {
      return {};
    }
  }

  dispose() {
    if (!this.closed) this.child.kill("SIGKILL");
    running.delete(this);
    rmSync(this.dir, { recursive: true, force: true });
  }
}

after(() => {
  for (const helper of [...running]) helper.dispose();
});

describe("list", () => {
  it("reports providers with their sign-in methods and state", async () => {
    const helper = new Helper();
    writeFileSync(helper.authPath, JSON.stringify({ anthropic: { type: "api_key", key: "sk-preexisting" } }), {
      mode: 0o600,
    });
    helper.send({ cmd: "list" });
    const { event } = await helper.until("providers");
    assert.equal(await helper.done().then((done) => done.ok), true);

    const byId = new Map(event.providers.map((provider) => [provider.id, provider]));
    assert.deepEqual(byId.get("fake-oauth").methods, ["oauth", "api_key"]);
    assert.deepEqual(byId.get("fake-secret").methods, ["api_key"]);
    assert.equal(byId.get("fake-secret").connected, false);
    assert.equal(byId.get("anthropic").connected, true);
    assert.equal(byId.get("anthropic").source, "stored");
    assert.deepEqual(byId.get("anthropic").methods, ["api_key"]);
    assert.equal(byId.get("anthropic").unsupported.oauth, "Usá una API key de Anthropic");
    // No sign-in method -> not offered here at all.
    assert.equal(byId.has("ambient-only"), false);
    // Never a secret: not the stored key, not an OAuth token.
    assert.equal(helper.raw.includes("sk-preexisting"), false);
    helper.dispose();
  });
});

describe("api_key sign-in", () => {
  it("asks for the key in secret and stores it without printing it", async () => {
    const helper = new Helper();
    helper.send({ cmd: "login", providerId: "fake-secret", method: "api_key" });
    const prompt = await helper.next();
    assert.equal(prompt.type, "prompt");
    assert.equal(prompt.secret, true);
    assert.equal(prompt.input, "password");
    assert.equal(typeof prompt.id, "number");

    helper.send({ cmd: "answer", id: prompt.id, value: TYPED_KEY });
    const finished = await helper.done();
    assert.deepEqual(finished, { type: "done", ok: true });
    assert.deepEqual(helper.readAuth()["fake-secret"], { type: "api_key", key: TYPED_KEY });
    assert.equal(helper.raw.includes(TYPED_KEY), false);
    assert.equal(helper.stderr.includes(TYPED_KEY), false);
    helper.dispose();
  });

  it("reports an unknown prompt id without failing the sign-in", async () => {
    const helper = new Helper();
    helper.send({ cmd: "login", providerId: "fake-secret", method: "api_key" });
    const prompt = await helper.next();
    helper.send({ cmd: "answer", id: prompt.id + 99, value: "x" });
    assert.equal((await helper.next()).type, "progress");
    helper.send({ cmd: "answer", id: prompt.id, value: TYPED_KEY });
    assert.equal((await helper.done()).ok, true);
    helper.dispose();
  });
});

describe("oauth sign-in", () => {
  it("relays the auth URL, the prompt and the answer", async () => {
    const helper = new Helper();
    helper.send({ cmd: "login", providerId: "fake-oauth", method: "oauth" });
    const url = await helper.next();
    assert.equal(url.type, "auth_url");
    assert.equal(url.url, "https://example.test/authorize");
    assert.equal(url.instructions, "Pegá el código que te muestra el navegador.");

    const prompt = await helper.next();
    assert.equal(prompt.type, "prompt");
    assert.equal(prompt.secret, false);
    assert.equal(prompt.message, "Código de verificación");

    helper.send({ cmd: "answer", id: prompt.id, value: "123456" });
    const progress = await helper.next();
    assert.equal(progress.type, "progress");
    assert.equal((await helper.done()).ok, true);
    assert.equal(helper.readAuth()["fake-oauth"].type, "oauth");
    assert.equal(helper.raw.includes("fake-oauth-access"), false);
    helper.dispose();
  });

  it("relays a device code", async () => {
    const helper = new Helper();
    helper.send({ cmd: "login", providerId: "fake-device", method: "oauth" });
    const device = await helper.next();
    assert.deepEqual(device, { type: "device_code", code: "ABCD-1234", url: "https://example.test/device" });
    assert.equal((await helper.next()).type, "progress");
    assert.equal((await helper.done()).ok, true);
    helper.dispose();
  });

  it("refuses Anthropic subscription OAuth", async () => {
    const helper = new Helper();
    helper.send({ cmd: "login", providerId: "anthropic", method: "oauth" });
    assert.deepEqual(await helper.done(), {
      type: "done",
      ok: false,
      error: "Usá una API key de Anthropic",
    });
    assert.deepEqual(helper.readAuth(), {});
    helper.dispose();
  });

  it("cancels a sign-in that never finishes", async () => {
    const helper = new Helper();
    helper.send({ cmd: "login", providerId: "fake-hang", method: "oauth" });
    assert.equal((await helper.next()).type, "prompt");
    helper.send({ cmd: "cancel" });
    assert.deepEqual(await helper.done(), { type: "done", ok: false, error: "cancelado" });
    helper.dispose();
  });
});

describe("refusals", () => {
  it("refuses an unknown provider", async () => {
    const helper = new Helper();
    helper.send({ cmd: "login", providerId: "nope", method: "oauth" });
    const done = await helper.done();
    assert.equal(done.ok, false);
    assert.match(done.error, /proveedor desconocido: nope/);
    helper.dispose();
  });

  it("refuses a method the provider does not offer", async () => {
    const helper = new Helper();
    helper.send({ cmd: "login", providerId: "fake-secret", method: "oauth" });
    const done = await helper.done();
    assert.equal(done.ok, false);
    assert.match(done.error, /no ofrece/);
    helper.dispose();
  });

  it("refuses an unknown command", async () => {
    const helper = new Helper();
    helper.send({ cmd: "nope" });
    const done = await helper.done();
    assert.equal(done.ok, false);
    helper.dispose();
  });
});

describe("logout", () => {
  it("removes the stored credential", async () => {
    const helper = new Helper();
    writeFileSync(
      helper.authPath,
      JSON.stringify({ "fake-secret": { type: "api_key", key: TYPED_KEY } }),
      { mode: 0o600 },
    );
    helper.send({ cmd: "logout", providerId: "fake-secret" });
    assert.deepEqual(await helper.done(), { type: "done", ok: true });
    assert.equal("fake-secret" in helper.readAuth(), false);
    helper.dispose();
  });

  it("refuses an unknown provider", async () => {
    const helper = new Helper();
    helper.send({ cmd: "logout", providerId: "nope" });
    const done = await helper.done();
    assert.equal(done.ok, false);
    assert.match(done.error, /proveedor desconocido: nope/);
    helper.dispose();
  });
});

describe("packaging", () => {
  it("pins the Pi SDK version the installed gentle-shell bundles", async () => {
    const pkg = JSON.parse(readFileSync(join(HERE, "..", "package.json"), "utf-8"));
    const sdk = await import(join(HERE, "..", "src", "sdk.js"));
    assert.equal(pkg.dependencies["@earendil-works/pi-coding-agent"], sdk.PINNED_SDK_VERSION);
    assert.match(sdk.PINNED_SDK_VERSION, /^\d+\.\d+\.\d+$/);
  });

  it("prints its version and the expected SDK version", () => {
    const child = spawn(process.execPath, [CLI, "--version"], { stdio: ["ignore", "pipe", "ignore"] });
    let out = "";
    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (chunk) => {
      out += chunk;
    });
    return new Promise((resolve) => {
      child.on("exit", () => {
        assert.match(out, /gs-dot-auth-helper 1\.0\.0 \(pi-coding-agent \d+\.\d+\.\d+\)/);
        resolve();
      });
    });
  });
});

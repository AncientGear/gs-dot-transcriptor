// The three operations the daemon asks for: list providers, log in, log out.
//
// Everything here works on the engine's own auth.json through Pi's
// `ModelRuntime`, so a sign-in done from the dot is exactly the credential the
// RPC engine (and `pi` in a terminal) will use. Nothing secret is printed:
// prompt answers only travel in, and never come back out.

/**
 * Methods this flow refuses on purpose, mirroring Gentle Dot: an Anthropic
 * subscription token cannot be obtained from here, so only an API key is
 * offered.
 */
export const UNSUPPORTED_METHODS = {
  anthropic: {
    oauth: "Usá una API key de Anthropic",
  },
};

export function unsupportedReason(providerId, method) {
  return UNSUPPORTED_METHODS[providerId]?.[method];
}

function message(error) {
  return error instanceof Error ? error.message : String(error);
}

/** The sign-in methods this flow can offer for a provider, refused ones removed. */
export function signInMethods(provider) {
  const methods = [];
  if (provider?.auth?.oauth) methods.push("oauth");
  if (typeof provider?.auth?.apiKey?.login === "function") methods.push("api_key");
  return methods.filter((method) => !unsupportedReason(provider.id, method));
}

function unsupportedMap(provider) {
  const map = {};
  for (const method of ["oauth", "api_key"]) {
    const reason = UNSUPPORTED_METHODS[provider.id]?.[method];
    if (reason && provider?.auth?.[method === "oauth" ? "oauth" : "apiKey"]) map[method] = reason;
  }
  return Object.keys(map).length ? map : undefined;
}

export async function listStored(runtime) {
  try {
    const stored = await runtime.listCredentials();
    return Array.isArray(stored) ? stored : [];
  } catch {
    return []; // a broken auth.json must not hide the provider list
  }
}

/** Providers with a sign-in method, whether credentials exist, and never a secret. */
export async function listProviders(runtime) {
  const stored = await listStored(runtime);
  const entries = [];
  for (const provider of runtime.getProviders()) {
    const methods = signInMethods(provider);
    if (methods.length === 0) continue; // ambient-only: nothing to sign in to here
    const credential = stored.find((item) => item.providerId === provider.id);
    let status;
    try {
      status = runtime.getProviderAuthStatus(provider.id);
    } catch {
      status = undefined;
    }
    const entry = {
      id: provider.id,
      name: provider.name ?? provider.id,
      methods,
      connected: Boolean(credential) || Boolean(status?.configured),
    };
    if (credential) {
      entry.type = credential.type;
      entry.source = "stored";
    } else if (status?.source) {
      entry.source = status.source;
    }
    const unsupported = unsupportedMap(provider);
    if (unsupported) entry.unsupported = unsupported;
    entries.push(entry);
  }
  return entries.sort((a, b) => a.id.localeCompare(b.id));
}

function promptEvent(id, prompt) {
  const input = { secret: "password", select: "select", manual_code: "code" }[prompt?.type] ?? "text";
  const event = {
    type: "prompt",
    id,
    message: prompt?.message ?? "",
    secret: prompt?.type === "secret",
    input,
  };
  if (prompt?.placeholder) event.placeholder = prompt.placeholder;
  if (prompt?.type === "select" && Array.isArray(prompt.options)) {
    event.options = prompt.options.map((option) => ({
      id: String(option.id),
      label: option.label ?? String(option.id),
    }));
  }
  return event;
}

function notifyEvents(event) {
  switch (event?.type) {
    case "auth_url":
      return [
        {
          type: "auth_url",
          url: event.url,
          ...(event.instructions ? { instructions: event.instructions } : {}),
        },
      ];
    case "device_code":
      return [{ type: "device_code", code: event.userCode, url: event.verificationUri }];
    case "info":
      return [{ type: "progress", message: event.message ?? "" }];
    case "progress":
      return [{ type: "progress", message: event.message ?? "" }];
    default:
      return [{ type: "progress", message: event?.message ?? "…" }];
  }
}

/**
 * Validate the request and start the sign-in.
 *
 * Returns a handle with `done` (the final `{ok, error?}`), `answer(id, value)`
 * and `cancel()`. Validation failures come back as `error` instead of throwing,
 * so the CLI can answer with a single `done`.
 */
export function createLoginSession(runtime, request, io) {
  const providerId = request?.providerId;
  const method = request?.method;
  const provider = runtime.getProvider(providerId);
  const refuse = (error) => ({
    error,
    done: Promise.resolve({ ok: false, error }),
    answer() {},
    cancel() {},
  });
  if (!provider) return refuse(`proveedor desconocido: ${providerId}`);
  const unsupported = unsupportedReason(provider.id, method);
  if (unsupported) return refuse(unsupported);
  if (!signInMethods(provider).includes(method)) {
    return refuse(`${provider.name ?? provider.id} no ofrece ${method === "oauth" ? "una sesión" : "una API key"}`);
  }

  const controller = new AbortController();
  const pending = new Map();
  let nextId = 1;

  const interaction = {
    signal: controller.signal,
    prompt(prompt) {
      const id = nextId++;
      io.emit(promptEvent(id, prompt));
      return new Promise((resolve, reject) => {
        pending.set(id, { resolve, reject });
        prompt?.signal?.addEventListener(
          "abort",
          () => {
            if (pending.delete(id)) reject(new Error("prompt cancelled"));
          },
          { once: true },
        );
      });
    },
    notify(event) {
      for (const mapped of notifyEvents(event)) io.emit(mapped);
    },
  };

  const done = (async () => {
    try {
      await runtime.login(provider.id, method, interaction);
      await runtime.settleCredentialWrites?.();
      return { ok: true };
    } catch (error) {
      return { ok: false, error: message(error) };
    }
  })();

  return {
    done,
    answer(id, value) {
      const numeric = Number(id);
      const entry = pending.get(numeric);
      if (!entry) throw new Error(`no hay un pedido pendiente con id ${id}`);
      pending.delete(numeric);
      entry.resolve(String(value));
    },
    cancel() {
      controller.abort();
      for (const entry of pending.values()) entry.reject(new Error("Login cancelled"));
      pending.clear();
    },
  };
}

/** Remove the stored credential for a provider (env vars and models.json stay). */
export async function logout(runtime, providerId) {
  const stored = await listStored(runtime);
  const provider = runtime.getProvider(providerId);
  const credential = stored.find((item) => item.providerId === (provider?.id ?? providerId));
  if (!provider && !credential) throw new Error(`proveedor desconocido: ${providerId}`);
  if (!credential) return { removed: false }; // nothing stored: nothing to do
  await runtime.logout(credential.providerId);
  await runtime.settleCredentialWrites?.();
  return { removed: true };
}

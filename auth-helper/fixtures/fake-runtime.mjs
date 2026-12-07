// A stand-in for Pi's `ModelRuntime` so the helper's tests run without the SDK
// and without any network. It exposes exactly what the helper uses:
// getProviders / getProvider / listCredentials / getProviderAuthStatus /
// login / logout / settleCredentialWrites, and it persists credentials to
// authPath the way the real store does (whole file, mode 0600).

import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

const SECRET_KEY = "sk-fake-secret-should-never-be-printed";
const OAUTH_ACCESS = "fake-oauth-access-should-never-be-printed";

function readStore(authPath) {
  try {
    return JSON.parse(readFileSync(authPath, "utf-8"));
  } catch {
    return {};
  }
}

function writeStore(authPath, data) {
  const directory = dirname(authPath);
  if (!existsSync(directory)) mkdirSync(directory, { recursive: true, mode: 0o700 });
  writeFileSync(authPath, `${JSON.stringify(data, null, 2)}\n`, { encoding: "utf-8", mode: 0o600 });
}

function provider(id, name, auth) {
  return { id, name, auth, getModels: () => [] };
}

export async function createModelRuntime({ authPath }) {
  const store = readStore(authPath);

  // `fake-secret` stores the API key the user typed, so a test can prove the
  // answer travelled in and was never echoed back.
  const providers = [
    provider("fake-oauth", "Fake OAuth", {
      oauth: {
        name: "Fake OAuth",
        async login(interaction) {
          interaction.notify({
            type: "auth_url",
            url: "https://example.test/authorize",
            instructions: "Pegá el código que te muestra el navegador.",
          });
          const code = await interaction.prompt({ type: "text", message: "Código de verificación" });
          interaction.notify({ type: "progress", message: "Canjeando el código…" });
          store["fake-oauth"] = { type: "oauth", access: OAUTH_ACCESS, refresh: "fake-refresh", expires: Date.now() + 3.6e6 };
          writeStore(authPath, store);
          return { ok: true, code };
        },
      },
      apiKey: {
        name: "Fake OAuth API key",
        async login(interaction) {
          const key = await interaction.prompt({ type: "secret", message: "API key de Fake OAuth" });
          store["fake-oauth"] = { type: "api_key", key };
          writeStore(authPath, store);
          return { type: "api_key", key };
        },
      },
    }),
    provider("fake-secret", "Fake API key", {
      apiKey: {
        name: "Fake API key",
        async login(interaction) {
          const question = interaction.prompt({ type: "secret", message: "API key de Fake" });
          const key = await question;
          store["fake-secret"] = { type: "api_key", key };
          writeStore(authPath, store);
          return { type: "api_key", key };
        },
      },
    }),
    provider("fake-device", "Fake device code", {
      oauth: {
        name: "Fake device code",
        async login(interaction) {
          interaction.notify({
            type: "device_code",
            userCode: "ABCD-1234",
            verificationUri: "https://example.test/device",
          });
          interaction.notify({ type: "progress", message: "Esperando la confirmación…" });
          store["fake-device"] = { type: "oauth", access: OAUTH_ACCESS, refresh: "fake-refresh", expires: Date.now() + 3.6e6 };
          writeStore(authPath, store);
          return { ok: true };
        },
      },
    }),
    provider("fake-hang", "Fake slow", {
      oauth: {
        name: "Fake slow",
        async login(interaction) {
          await interaction.prompt({ type: "text", message: "Nunca termina" });
          return { ok: true };
        },
      },
    }),
    provider("anthropic", "Anthropic", {
      oauth: {
        name: "Anthropic (Claude Pro/Max)",
        async login() {
          return { ok: true };
        },
      },
      apiKey: {
        name: "Anthropic API key",
        async login(interaction) {
          const key = await interaction.prompt({ type: "secret", message: "API key de Anthropic" });
          store.anthropic = { type: "api_key", key };
          writeStore(authPath, store);
          return { type: "api_key", key };
        },
      },
    }),
    // Ambient credentials only: no way to sign in from the dot.
    provider("ambient-only", "Ambient only", { apiKey: { name: "AWS profile" } }),
  ];

  const byId = new Map(providers.map((item) => [item.id, item]));

  return {
    getProviders: () => providers,
    getProvider: (id) => byId.get(id),
    listCredentials: async () =>
      Object.entries(store).map(([providerId, credential]) => ({ providerId, type: credential.type })),
    getProviderAuthStatus: (id) => ({ configured: Boolean(store[id]), source: store[id] ? "stored" : undefined }),
    login: async (providerId, method, interaction) => {
      const entry = byId.get(providerId);
      const auth = method === "oauth" ? entry?.auth.oauth : entry?.auth.apiKey;
      if (!auth?.login) throw new Error(`${providerId} no ofrece ${method}`);
      return auth.login(interaction);
    },
    logout: async (providerId) => {
      delete store[providerId];
      writeStore(authPath, store);
    },
    settleCredentialWrites: async () => {},
  };
}

export const FAKE_SECRET_KEY = SECRET_KEY;
export const FAKE_OAUTH_ACCESS = OAUTH_ACCESS;

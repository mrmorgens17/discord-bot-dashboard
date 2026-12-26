import fs from "node:fs";
import path from "node:path";
import readline from "node:readline";
import { fileURLToPath } from "node:url";

const SERVER_DIR = path.dirname(fileURLToPath(import.meta.url));
const ENV_PATH = path.join(SERVER_DIR, ".env");

const NVIDIA_API_URL = "https://integrate.api.nvidia.com/v1/chat/completions";
const OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions";

const DEFAULT_NVIDIA_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b";
const DEFAULT_OPENROUTER_MODEL = "nvidia/nemotron-3-ultra-550b-a55b";

const NVIDIA_PLACEHOLDERS = ["nvapi-DEIN-KEY-HIER"];
const OPENROUTER_PLACEHOLDERS = ["sk-or-DEIN-KEY-HIER"];

const REQUEST_TIMEOUT_MS = 180000;

const ASK_NEMOTRON_TOOL = {
  name: "ask_nemotron",
  description:
    "Sendet eine Frage oder Aufgabe an NVIDIA Nemotron über NVIDIA NIM (Standard: nvidia/nemotron-3.5-super-vl-120b-a12b) oder OpenRouter (Standard: nvidia/nemotron-3-ultra-550b-a55b, sobald OPENROUTER_API_KEY gesetzt ist).",
  inputSchema: {
    type: "object",
    properties: {
      prompt: {
        type: "string",
        description: "Frage oder Aufgabe für Nemotron.",
      },
      system: {
        type: "string",
        description: "Optionaler System-Prompt.",
      },
      provider: {
        type: "string",
        enum: ["auto", "nvidia", "openrouter"],
        description:
          "Provider-Auswahl: 'auto' (nutzt OpenRouter für Ultra sobald OPENROUTER_API_KEY gesetzt ist, sonst NVIDIA NIM), 'nvidia' oder 'openrouter'.",
        default: "auto",
      },
      model: {
        type: "string",
        description:
          "Optionale Modell-ID (z. B. nvidia/nemotron-3.5-super-vl-120b-a12b für NVIDIA NIM oder nvidia/nemotron-3-ultra-550b-a55b für OpenRouter).",
      },
      enable_thinking: {
        type: "boolean",
        description:
          "Aktiviert das interne Thinking/Reasoning bei NVIDIA NIM (chat_template_kwargs.enable_thinking).",
        default: true,
      },
      include_reasoning: {
        type: "boolean",
        description:
          "Gibt den internen Gedankengang (reasoning_content / reasoning) zusätzlich mit aus.",
        default: false,
      },
      temperature: {
        type: "number",
        description: "Sampling-Temperatur (0 bis 2).",
        default: 1,
        minimum: 0,
        maximum: 2,
      },
      top_p: {
        type: "number",
        description: "Nucleus-Sampling (0 bis 1).",
        default: 0.95,
        minimum: 0,
        maximum: 1,
      },
      max_tokens: {
        type: "integer",
        description: "Maximale Ausgabelänge in Tokens (1 bis 16384).",
        default: 4096,
        minimum: 1,
        maximum: 16384,
      },
    },
    required: ["prompt"],
  },
};

function sanitizeValue(value, placeholders = []) {
  if (typeof value !== "string") {
    return null;
  }
  const trimmed = value.trim();
  if (!trimmed || placeholders.includes(trimmed)) {
    return null;
  }
  return trimmed;
}

function getEnvValue(keyName, placeholders = []) {
  const envVal = sanitizeValue(process.env[keyName], placeholders);
  if (envVal) {
    return envVal;
  }

  try {
    const content = fs.readFileSync(ENV_PATH, "utf8");
    const lines = content.split(/\r?\n/);
    const pattern = new RegExp(`^(?:export\\s+)?${keyName}\\s*=\\s*(.*)$`);
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line || line.startsWith("#")) {
        continue;
      }
      const match = line.match(pattern);
      if (!match) {
        continue;
      }
      let value = match[1].trim();
      if (
        (value.startsWith('"') && value.endsWith('"') && value.length >= 2) ||
        (value.startsWith("'") && value.endsWith("'") && value.length >= 2)
      ) {
        value = value.slice(1, -1);
      }
      return sanitizeValue(value, placeholders);
    }
  } catch (err) {
    if (err?.code !== "ENOENT") {
      process.stderr.write(`Fehler beim Lesen von ${ENV_PATH}: ${err.message}\n`);
    }
  }

  return null;
}

function writeResponse(payload) {
  process.stdout.write(`${JSON.stringify(payload)}\n`);
}

function sendResult(id, result) {
  writeResponse({ jsonrpc: "2.0", id, result });
}

function sendError(id, code, message, data) {
  const error = { code, message };
  if (data !== undefined) {
    error.data = data;
  }
  writeResponse({ jsonrpc: "2.0", id, error });
}

function toolError(text) {
  return {
    isError: true,
    content: [{ type: "text", text }],
  };
}

function toolText(text) {
  return {
    content: [{ type: "text", text }],
  };
}

function extractApiErrorMessage(rawText) {
  if (!rawText) {
    return "Keine Fehlerdetails vom Server erhalten.";
  }
  try {
    const parsed = JSON.parse(rawText);
    if (typeof parsed?.error === "string") {
      return parsed.error;
    }
    if (typeof parsed?.error?.message === "string") {
      return parsed.error.message;
    }
    if (typeof parsed?.detail === "string") {
      return parsed.detail;
    }
    if (typeof parsed?.message === "string") {
      return parsed.message;
    }
  } catch {
    // Plain-text fallback below.
  }
  return rawText.slice(0, 1000);
}

function resolveProviderAndModel(requestedProvider, requestedModel) {
  const nvidiaKey = getEnvValue("NVIDIA_API_KEY", NVIDIA_PLACEHOLDERS);
  const openRouterKey = getEnvValue("OPENROUTER_API_KEY", OPENROUTER_PLACEHOLDERS);

  if (requestedProvider === "openrouter") {
    if (!openRouterKey) {
      return {
        error: `Kein OPENROUTER_API_KEY konfiguriert. Bitte trage deinen Key (sk-or-...) von https://openrouter.ai/settings/keys in ${ENV_PATH} ein.`,
      };
    }
    return {
      provider: "openrouter",
      apiKey: openRouterKey,
      model: requestedModel || DEFAULT_OPENROUTER_MODEL,
    };
  }

  if (requestedProvider === "nvidia") {
    if (!nvidiaKey) {
      return {
        error: `Kein NVIDIA_API_KEY konfiguriert. Bitte trage deinen Key (nvapi-...) von https://build.nvidia.com in ${ENV_PATH} ein.`,
      };
    }
    return {
      provider: "nvidia",
      apiKey: nvidiaKey,
      model: requestedModel || DEFAULT_NVIDIA_MODEL,
    };
  }

  // "auto"
  if (requestedModel === DEFAULT_OPENROUTER_MODEL && openRouterKey) {
    return {
      provider: "openrouter",
      apiKey: openRouterKey,
      model: requestedModel,
    };
  }
  if (!requestedModel && openRouterKey) {
    return {
      provider: "openrouter",
      apiKey: openRouterKey,
      model: DEFAULT_OPENROUTER_MODEL,
    };
  }
  if (nvidiaKey) {
    return {
      provider: "nvidia",
      apiKey: nvidiaKey,
      model: requestedModel || DEFAULT_NVIDIA_MODEL,
    };
  }
  if (openRouterKey) {
    return {
      provider: "openrouter",
      apiKey: openRouterKey,
      model: requestedModel || DEFAULT_OPENROUTER_MODEL,
    };
  }

  return {
    error: `Kein API-Key konfiguriert. Bitte trage NVIDIA_API_KEY (nvapi-...) oder OPENROUTER_API_KEY (sk-or-...) in ${ENV_PATH} ein (oder setze die entsprechende Umgebungsvariable).`,
  };
}

async function handleAskNemotron(args) {
  const prompt = typeof args?.prompt === "string" ? args.prompt.trim() : "";
  if (!prompt) {
    return toolError("Der Parameter 'prompt' muss ein nicht-leerer Text sein.");
  }

  const rawProvider =
    typeof args?.provider === "string" ? args.provider.trim().toLowerCase() : "auto";
  if (!["auto", "nvidia", "openrouter"].includes(rawProvider)) {
    return toolError(
      `Ungültiger provider '${rawProvider}'. Erlaubt sind: 'auto', 'nvidia', 'openrouter'.`
    );
  }

  const requestedModel =
    typeof args?.model === "string" ? args.model.trim() : "";

  const resolved = resolveProviderAndModel(rawProvider, requestedModel);
  if (resolved.error) {
    return toolError(resolved.error);
  }

  const { provider, apiKey, model } = resolved;
  const system = typeof args?.system === "string" ? args.system.trim() : "";
  const enableThinking =
    typeof args?.enable_thinking === "boolean" ? args.enable_thinking : true;
  const includeReasoning =
    typeof args?.include_reasoning === "boolean"
      ? args.include_reasoning
      : false;
  const temperature =
    typeof args?.temperature === "number" && Number.isFinite(args.temperature)
      ? args.temperature
      : 1;
  const topP =
    typeof args?.top_p === "number" && Number.isFinite(args.top_p)
      ? args.top_p
      : 0.95;
  const maxTokens =
    typeof args?.max_tokens === "number" && Number.isInteger(args.max_tokens)
      ? Math.min(16384, Math.max(1, args.max_tokens))
      : 4096;

  const messages = [];
  if (system) {
    messages.push({ role: "system", content: system });
  }
  messages.push({ role: "user", content: prompt });

  const isOpenRouter = provider === "openrouter";
  const apiUrl = isOpenRouter ? OPENROUTER_API_URL : NVIDIA_API_URL;
  const providerLabel = isOpenRouter ? "OpenRouter API" : "NVIDIA NIM API";

  const headers = {
    Authorization: `Bearer ${apiKey}`,
    "Content-Type": "application/json",
  };
  if (isOpenRouter) {
    headers["HTTP-Referer"] = "https://antigravity.google";
    headers["X-Title"] = "Antigravity Nemotron MCP";
  }

  const body = {
    model,
    messages,
    temperature,
    top_p: topP,
    max_tokens: maxTokens,
  };
  if (!isOpenRouter) {
    body.chat_template_kwargs = { enable_thinking: enableThinking };
  }

  let response;
  try {
    response = await fetch(apiUrl, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
  } catch (err) {
    const safeMsg = String(err?.message ?? err).replaceAll(apiKey, "[REDACTED]");
    return toolError(`Netzwerkfehler beim Aufruf der ${providerLabel}: ${safeMsg}`);
  }

  const rawText = await response.text();
  if (!response.ok) {
    const detail = extractApiErrorMessage(rawText).replaceAll(apiKey, "[REDACTED]");
    let hint = "";
    if (!isOpenRouter && response.status === 404 && model === DEFAULT_OPENROUTER_MODEL) {
      hint = `\n\nHinweis: '${DEFAULT_OPENROUTER_MODEL}' ist für diesen NVIDIA-Account offenbar noch nicht freigeschaltet. Nutze stattdessen '${DEFAULT_NVIDIA_MODEL}' oder trage OPENROUTER_API_KEY in ${ENV_PATH} ein.`;
    }
    return toolError(
      `${providerLabel} Fehler (HTTP ${response.status}): ${detail}${hint}`
    );
  }

  let data;
  try {
    data = JSON.parse(rawText);
  } catch {
    return toolError(`Ungültige JSON-Antwort von der ${providerLabel} erhalten.`);
  }

  const message = data?.choices?.[0]?.message;
  const content = typeof message?.content === "string" ? message.content : "";
  const reasoning =
    typeof message?.reasoning_content === "string"
      ? message.reasoning_content
      : typeof message?.reasoning === "string"
        ? message.reasoning
        : "";

  if (includeReasoning && reasoning) {
    return toolText(`<thinking>\n${reasoning}\n</thinking>\n\n${content}`);
  }
  if (content.trim()) {
    return toolText(content);
  }
  if (reasoning.trim()) {
    return toolText(
      `Hinweis: max_tokens (${maxTokens}) wurde bereits während des Thinking-Prozesses erreicht, daher liegt noch keine finale Antwort vor. Erhöhe 'max_tokens' oder setze 'enable_thinking: false'.\n\n<thinking>\n${reasoning}\n</thinking>`
    );
  }
  return toolError("Die API hat eine leere Antwort zurückgegeben.");
}

async function handleMessage(msg) {
  if (!msg || typeof msg !== "object" || Array.isArray(msg)) {
    sendError(null, -32600, "Invalid Request");
    return;
  }

  const { id, method, params } = msg;
  const isNotification = id === undefined || id === null;

  if (typeof method !== "string") {
    if (!isNotification) {
      sendError(id, -32600, "Invalid Request");
    }
    return;
  }

  if (isNotification) {
    return;
  }

  switch (method) {
    case "initialize": {
      sendResult(id, {
        protocolVersion:
          typeof params?.protocolVersion === "string"
            ? params.protocolVersion
            : "2025-03-26",
        capabilities: { tools: {} },
        serverInfo: {
          name: "nemotron-3-ultra",
          version: "1.1.0",
        },
      });
      return;
    }
    case "ping": {
      sendResult(id, {});
      return;
    }
    case "tools/list": {
      sendResult(id, { tools: [ASK_NEMOTRON_TOOL] });
      return;
    }
    case "tools/call": {
      if (params?.name !== ASK_NEMOTRON_TOOL.name) {
        sendResult(
          id,
          toolError(`Unbekanntes Tool: ${String(params?.name ?? "")}`)
        );
        return;
      }
      const result = await handleAskNemotron(params?.arguments);
      sendResult(id, result);
      return;
    }
    default: {
      sendError(id, -32601, "Method not found");
    }
  }
}

const rl = readline.createInterface({
  input: process.stdin,
  crlfDelay: Infinity,
});

const pending = new Set();

rl.on("line", (line) => {
  const trimmed = line.trim();
  if (!trimmed) {
    return;
  }

  let msg;
  try {
    msg = JSON.parse(trimmed);
  } catch {
    sendError(null, -32700, "Parse error");
    return;
  }

  const task = handleMessage(msg)
    .catch((err) => {
      process.stderr.write(`Interner Serverfehler: ${err?.stack ?? err}\n`);
      if (msg && msg.id !== undefined && msg.id !== null) {
        sendError(msg.id, -32603, "Internal error");
      }
    })
    .finally(() => {
      pending.delete(task);
    });

  pending.add(task);
});

rl.on("close", async () => {
  await Promise.allSettled(pending);
});

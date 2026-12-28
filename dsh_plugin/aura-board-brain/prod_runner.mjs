/**
 * Production board-resident `dsh` Cordis runtime launcher for AURA-X5.
 *
 * Boots genuine `@deepseek-ai/cordis` + `dsh-session` + `dsh-session-projection`
 * + `dsh-system-prompt` + `dsh-tools` + `dsh-tool-executor-native` + `dsh-llm`
 * + `dsh-llm-pi-ai` + `dsh-agent` + `dsh-agent-loop` + `@aura/dsh-plugin-board-brain`.
 *
 * Configuration is 100% environment-driven (zero hardcoded vendors, endpoints, or models):
 *   AURA_LLM_PROVIDER        (required) Provider route id (e.g. "openai", "openai-compat", ...)
 *   AURA_LLM_MODEL           (required) Model identifier served by that provider
 *   AURA_LLM_BASE_URL        (optional) Custom OpenAI-compatible / API base URL
 *   AURA_LLM_API             (optional) Wire protocol (default: "openai-completions" when BASE_URL is set)
 *   AURA_LLM_API_KEY_ENV     (optional) Env var holding the API key (default: "AURA_CLOUD_API_KEY")
 *   AURA_LLM_CONTEXT_WINDOW  (optional) Positive integer context window override
 *   AURA_LLM_MAX_TOKENS      (optional) Positive integer max output tokens override
 *   AURA_BODY_API_URL        (optional) Loopback body tools HTTP URL (default: "http://127.0.0.1:18080")
 *   AURA_DSH_WAKE_PORT       (optional) Loopback wake HTTP port (default: 3081)
 *   AURA_DSH_SESSION_ID      (optional) Resident Agent session id (default: "aura-board-brain-main")
 *   AURA_DSH_MODULES_DIR     (optional) Explicit directory containing `@deepseek-ai/*` dsh packages
 *   AURA_ENV_FILE            (optional) Optional env file to load unset vars from (default on Linux: /etc/aura.env)
 */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import * as boardBrainPlugin from './index.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, '..', '..', '..');

function loadEnvFileDefaults(envPath) {
  if (!envPath || !fs.existsSync(envPath)) return;
  let raw;
  try {
    raw = fs.readFileSync(envPath, 'utf8');
  } catch {
    return;
  }
  for (const line of raw.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith('#')) continue;
    const eq = trimmed.indexOf('=');
    if (eq <= 0) continue;
    const key = trimmed.slice(0, eq).trim();
    if (!key || process.env[key] !== undefined) continue;
    let val = trimmed.slice(eq + 1).trim();
    if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) {
      val = val.slice(1, -1);
    }
    process.env[key] = val;
  }
}

function discoverDshModulesDir() {
  const candidates = [];
  if (process.env.AURA_DSH_MODULES_DIR) {
    candidates.push(process.env.AURA_DSH_MODULES_DIR);
  }
  const boardRoot = path.resolve(__dirname, '..', '..');
  try {
    const nodePrefix = path.resolve(path.dirname(fs.realpathSync(process.execPath)), '..');
    candidates.push(
      path.join(nodePrefix, 'lib', 'node_modules', '@deepseek-ai', 'dsh', 'node_modules', '@deepseek-ai'),
    );
  } catch {
    // Ignore unresolvable execPath
  }
  candidates.push(
    path.join(boardRoot, 'node_modules', '@deepseek-ai', 'dsh', 'node_modules', '@deepseek-ai'),
    path.join(boardRoot, 'node_modules', '@deepseek-ai'),
    '/opt/aura_x5/node_modules/@deepseek-ai/dsh/node_modules/@deepseek-ai',
    '/opt/node/lib/node_modules/@deepseek-ai/dsh/node_modules/@deepseek-ai',
    '/usr/local/lib/node_modules/@deepseek-ai/dsh/node_modules/@deepseek-ai',
    '/usr/lib/node_modules/@deepseek-ai/dsh/node_modules/@deepseek-ai',
    path.join(os.homedir(), '.local', 'lib', 'node_modules', '@deepseek-ai', 'dsh', 'node_modules', '@deepseek-ai'),
  );
  const toolsDir = path.join(repoRoot, 'tools');
  if (fs.existsSync(toolsDir)) {
    try {
      for (const entry of fs.readdirSync(toolsDir)) {
        if (entry.startsWith('node-')) {
          candidates.push(
            path.join(toolsDir, entry, 'node_modules', '@deepseek-ai', 'dsh', 'node_modules', '@deepseek-ai'),
          );
        }
      }
    } catch {
      // Ignore unreadable tools dir
    }
  }
  for (const dir of candidates) {
    if (dir && fs.existsSync(path.join(dir, 'cordis', 'lib', 'index.js'))) {
      return dir;
    }
  }
  return null;
}

async function importDshPackage(modulesDir, pkg) {
  if (modulesDir) {
    const target = path.join(modulesDir, pkg, 'lib', 'index.js');
    if (fs.existsSync(target)) {
      return import(pathToFileURL(target).href);
    }
  }
  return import(`@deepseek-ai/${pkg}`);
}

function parseOptionalPositiveInt(raw, name) {
  if (raw === undefined || raw === null || String(raw).trim() === '') return undefined;
  const n = Number(raw);
  if (!Number.isInteger(n) || n <= 0) {
    throw new Error(`${name} must be a positive integer, got: ${raw}`);
  }
  return n;
}

function buildProviderConfigFromEnv() {
  const provider = String(process.env.AURA_LLM_PROVIDER || '').trim();
  const model = String(process.env.AURA_LLM_MODEL || '').trim();
  if (!provider) {
    throw new Error('AURA_LLM_PROVIDER is required (e.g. set in /etc/aura.env or process environment)');
  }
  if (!model) {
    throw new Error('AURA_LLM_MODEL is required (e.g. set in /etc/aura.env or process environment)');
  }
  const baseURL = String(process.env.AURA_LLM_BASE_URL || '').trim();
  const api = String(process.env.AURA_LLM_API || (baseURL ? 'openai-completions' : '')).trim();
  const apiKeyEnv = String(process.env.AURA_LLM_API_KEY_ENV || 'AURA_CLOUD_API_KEY').trim();
  if (apiKeyEnv && !String(process.env[apiKeyEnv] || '').trim()) {
    throw new Error(
      `API key environment variable ${apiKeyEnv} is empty; export ${apiKeyEnv} or update AURA_LLM_API_KEY_ENV`,
    );
  }
  const contextWindow = parseOptionalPositiveInt(process.env.AURA_LLM_CONTEXT_WINDOW, 'AURA_LLM_CONTEXT_WINDOW');
  const maxTokens = parseOptionalPositiveInt(process.env.AURA_LLM_MAX_TOKENS, 'AURA_LLM_MAX_TOKENS');

  const routeProfile = {};
  if (apiKeyEnv) routeProfile.apiKeyEnv = apiKeyEnv;
  if (api) routeProfile.api = api;
  if (baseURL) routeProfile.baseURL = baseURL;
  if (baseURL || contextWindow !== undefined || maxTokens !== undefined) {
    const modelEntry = { id: model };
    if (contextWindow !== undefined) modelEntry.contextWindow = contextWindow;
    if (maxTokens !== undefined) modelEntry.maxTokens = maxTokens;
    routeProfile.models = [modelEntry];
  }

  return {
    provider,
    model,
    piAiConfig: {
      providers: {
        [provider]: routeProfile,
      },
    },
  };
}

async function main() {
  const defaultEnvFile = process.platform === 'linux' ? '/etc/aura.env' : '';
  loadEnvFileDefaults(process.env.AURA_ENV_FILE || defaultEnvFile);

  const { provider, model, piAiConfig } = buildProviderConfigFromEnv();
  const bodyBaseUrl = process.env.AURA_BODY_API_URL || 'http://127.0.0.1:18080';
  const wakePort = Number(process.env.AURA_DSH_WAKE_PORT ?? 3081);
  const sessionId = String(process.env.AURA_DSH_SESSION_ID || 'aura-board-brain-main');
  const modulesDir = discoverDshModulesDir();

  const [cordis, sessionMod, projMod, promptMod, toolsMod, execMod, llmMod, piAiMod, agentMod, loopMod] =
    await Promise.all([
      importDshPackage(modulesDir, 'cordis'),
      importDshPackage(modulesDir, 'dsh-session'),
      importDshPackage(modulesDir, 'dsh-session-projection'),
      importDshPackage(modulesDir, 'dsh-system-prompt'),
      importDshPackage(modulesDir, 'dsh-tools'),
      importDshPackage(modulesDir, 'dsh-tool-executor-native'),
      importDshPackage(modulesDir, 'dsh-llm'),
      importDshPackage(modulesDir, 'dsh-llm-pi-ai'),
      importDshPackage(modulesDir, 'dsh-agent'),
      importDshPackage(modulesDir, 'dsh-agent-loop'),
    ]);

  const { Context } = cordis;
  const ctx = new Context();
  ctx.plugin(sessionMod.default ?? sessionMod);
  ctx.plugin(projMod.default ?? projMod);
  ctx.plugin(promptMod.default ?? promptMod);
  ctx.plugin(toolsMod.default ?? toolsMod);
  ctx.plugin(execMod.default ?? execMod);
  ctx.plugin(llmMod.default ?? llmMod);
  ctx.plugin(piAiMod.default ?? piAiMod, piAiConfig);
  ctx.plugin(agentMod.default ?? agentMod);
  ctx.plugin(loopMod.default ?? loopMod);

  let runtime = null;
  ctx.plugin({
    name: 'aura-board-brain-prod-boot',
    inject: ['tools', 'agents', 'systemPrompt', 'llm', 'agentLoop'],
    async apply(c) {
      runtime = await boardBrainPlugin.apply(c, {
        bodyBaseUrl,
        wakeHost: '127.0.0.1',
        wakePort,
        sessionId,
        agentOptions: { provider, model },
      });
      process.stdout.write(
        `READY ${JSON.stringify({
          resident: true,
          wake_port: runtime.wakePort,
          body_base_url: runtime.bodyBaseUrl,
          provider,
          model,
          session_id: runtime.sessionId,
        })}\n`,
      );
    },
  });

  const shutdown = async () => {
    try {
      await runtime?.close?.();
      await ctx.fiber?.dispose?.();
    } finally {
      process.exit(0);
    }
  };
  process.on('SIGINT', shutdown);
  process.on('SIGTERM', shutdown);
}

main().catch((err) => {
  process.stderr.write(`[aura-board-brain] fatal startup error: ${err?.stack || err}\n`);
  process.exit(1);
});

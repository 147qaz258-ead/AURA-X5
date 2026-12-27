/**
 * Real resident `dsh` Cordis runtime launcher for Step 3A Phase 2 E2E integration tests.
 *
 * Boots genuine `@deepseek-ai/cordis` + `dsh-session` + `dsh-system-prompt` + `dsh-tools`
 * + `dsh-llm` + `dsh-agent` + `dsh-agent-loop` + `@aura/dsh-plugin-board-brain`, injecting
 * a deterministic test LlmAdapter so the full AgentLoop -> ToolRuntime -> BodyToolsHTTP
 * closed loop executes without external API keys.
 */
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import * as boardBrainPlugin from './index.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, '..', '..', '..');
const dshNm =
  process.env.AURA_DSH_MODULES_DIR ||
  path.join(repoRoot, 'tools', 'node-v24.14.0-win-x64', 'node_modules', '@deepseek-ai', 'dsh', 'node_modules', '@deepseek-ai');

async function importDsh(pkg) {
  return import(pathToFileURL(path.join(dshNm, pkg, 'lib', 'index.js')).href);
}

function extractLastWakeSignal(messages) {
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const m = messages[i];
    if (m.role !== 'user') continue;
    const text = (m.content || [])
      .filter((b) => b.type === 'text')
      .map((b) => b.text)
      .join('\n');
    const idx = text.indexOf('[BOARD_WAKE_SIGNAL]');
    if (idx >= 0) {
      const rest = text.slice(idx + '[BOARD_WAKE_SIGNAL]'.length).trim();
      const firstLine = rest.split(/\r?\n/, 1)[0].trim();
      try {
        return JSON.parse(firstLine);
      } catch {
        return null;
      }
    }
  }
  return null;
}

function findLastToolResultAfterLastUser(messages) {
  let lastUserIdx = -1;
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    if (messages[i].role === 'user') {
      lastUserIdx = i;
      break;
    }
  }
  const results = [];
  for (let i = lastUserIdx + 1; i < messages.length; i += 1) {
    if (messages[i].role === 'tool') {
      const text = (messages[i].content || [])
        .filter((b) => b.type === 'text')
        .map((b) => b.text)
        .join('');
      try {
        results.push(JSON.parse(text));
      } catch {
        results.push({ raw: text });
      }
    }
  }
  return results;
}

async function main() {
  const bodyBaseUrl = process.env.AURA_BODY_API_URL || 'http://127.0.0.1:18080';
  const wakePort = Number(process.env.AURA_DSH_WAKE_PORT ?? 0);

  const [cordis, sessionMod, projMod, promptMod, toolsMod, execMod, llmMod, agentMod, loopMod] = await Promise.all([
    importDsh('cordis'),
    importDsh('dsh-session'),
    importDsh('dsh-session-projection'),
    importDsh('dsh-system-prompt'),
    importDsh('dsh-tools'),
    importDsh('dsh-tool-executor-native'),
    importDsh('dsh-llm'),
    importDsh('dsh-agent'),
    importDsh('dsh-agent-loop'),
  ]);

  const { Context } = cordis;
  const { LlmAdapter } = llmMod;

  let callSeq = 0;
  class DeterministicBoardTestAdapter extends LlmAdapter {
    resolveModel(provider, modelId) {
      return {
        provider,
        id: modelId,
        name: modelId,
        context: { contextWindow: 32768 },
      };
    }

    async *stream(options) {
      const messages = options.messages || [];
      const signal = extractLastWakeSignal(messages) || {};
      const toolResults = findLastToolResultAfterLastUser(messages);
      const traceId = signal.trace_id || `tr-e2e-${++callSeq}`;
      const payload = signal.payload || {};

      // Step 1 of turn: always call read_body_context first
      if (toolResults.length === 0) {
        const cid = `call_ctx_${++callSeq}`;
        const args = JSON.stringify({ trace_id: traceId, include_memories: false });
        yield { type: 'block-start', index: 0, blockType: 'tool-call', id: cid, name: 'read_body_context' };
        yield {
          type: 'block-end',
          index: 0,
          block: { type: 'tool-call', id: cid, name: 'read_body_context', arguments: args },
        };
        yield { type: 'usage', usage: { inputTokens: 20, outputTokens: 12, totalTokens: 32 } };
        yield { type: 'finish', reason: { kind: 'tool-calls' } };
        return;
      }

      // Step 2 of turn: decide SILENT vs ACTION_CARD strictly under finite output protocol
      if (toolResults.length === 1) {
        const cid = `call_dec_${++callSeq}`;
        if (payload.expect_action === 'ACTION_CARD') {
          const cardArgs = JSON.stringify({
            mode: 'ACTION_CARD',
            trace_id: traceId,
            title: String(payload.card_title || '即将开始的联调会议'),
            reason: String(payload.card_reason || '日历显示 10 分钟后有项目联调且你当前在写代码。'),
            buttons: [
              { id: 'btn_accept', label: '准时参加', intent: 'accept' },
              { id: 'btn_snooze', label: '稍后提醒', intent: 'snooze' },
              { id: 'btn_dismiss', label: '忽略', intent: 'dismiss' },
            ],
            action_type: 'notify_only',
          });
          yield { type: 'block-start', index: 0, blockType: 'tool-call', id: cid, name: 'screen_surface' };
          yield {
            type: 'block-end',
            index: 0,
            block: { type: 'tool-call', id: cid, name: 'screen_surface', arguments: cardArgs },
          };
        } else {
          const silentArgs = JSON.stringify({
            trace_id: traceId,
            reason: String(payload.silent_reason || '用户正在专注编码，无紧急截止项，保持安静。'),
            next_check_hint_s: 180,
          });
          yield { type: 'block-start', index: 0, blockType: 'tool-call', id: cid, name: 'sleep_silent' };
          yield {
            type: 'block-end',
            index: 0,
            block: { type: 'tool-call', id: cid, name: 'sleep_silent', arguments: silentArgs },
          };
        }
        yield { type: 'usage', usage: { inputTokens: 40, outputTokens: 24, totalTokens: 64 } };
        yield { type: 'finish', reason: { kind: 'tool-calls' } };
        return;
      }

      // Step 3 of turn: close turn cleanly
      yield { type: 'block-start', index: 0, blockType: 'text' };
      yield { type: 'block-end', index: 0, block: { type: 'text', text: 'OK' } };
      yield { type: 'usage', usage: { inputTokens: 50, outputTokens: 4, totalTokens: 54 } };
      yield { type: 'finish', reason: { kind: 'stop' } };
    }
  }

  const ctx = new Context();
  ctx.plugin(sessionMod.default ?? sessionMod);
  ctx.plugin(projMod.default ?? projMod);
  ctx.plugin(promptMod.default ?? promptMod);
  ctx.plugin(toolsMod.default ?? toolsMod);
  ctx.plugin(execMod.default ?? execMod);
  ctx.plugin(llmMod.default ?? llmMod);
  ctx.plugin(agentMod.default ?? agentMod);
  ctx.plugin(loopMod.default ?? loopMod);

  let runtime = null;
  ctx.plugin({
    name: 'e2e-test-adapter',
    inject: ['llm'],
    apply(c) {
      c.llm.registerAdapter(['test-board'], new DeterministicBoardTestAdapter());
    },
  });

  ctx.plugin({
    name: 'e2e-board-brain-boot',
    inject: ['tools', 'agents', 'systemPrompt', 'llm', 'agentLoop'],
    async apply(c) {
      runtime = await boardBrainPlugin.apply(c, {
        bodyBaseUrl,
        wakeHost: '127.0.0.1',
        wakePort,
        agentOptions: { provider: 'test-board', model: 'deterministic-v1' },
      });
      process.stdout.write(
        `READY ${JSON.stringify({ wake_port: runtime.wakePort, body_base_url: runtime.bodyBaseUrl })}\n`,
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
  process.stderr.write(`${err?.stack || err}\n`);
  process.exit(1);
});

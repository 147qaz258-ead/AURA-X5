/**
 * @aura/dsh-plugin-board-brain — Board-Resident `dsh` Central Brain Cordis Plugin.
 *
 * Control-inversion architecture (Step 3A Phase 2):
 *   1. Registers the 4 stateless atomic body tools via `ctx.tools.register(...)`,
 *      proxying execution strictly over loopback `POST http://127.0.0.1:18080/api/body/invoke`.
 *   2. Locks the finite output protocol in `ctx.systemPrompt.section(...)`:
 *      only `SILENT` (`sleep_silent`), `TIMELINE_NOTE`, or `ACTION_CARD` (title + 1-sentence reason + 1..3 buttons).
 *   3. Exposes loopback-only `POST http://127.0.0.1:3081/wake` (and `GET /health`)
 *      to wake the single resident `AgentLoop` via `agent.send(..., 'next-turn', true)`.
 */
import http from 'node:http';
import crypto from 'node:crypto';

export const name = 'aura-board-brain';
export const inject = ['tools', 'agents', 'systemPrompt'];

export const BODY_TOOL_NAMES = Object.freeze([
  'read_body_context',
  'screen_surface',
  'body_feedback',
  'sleep_silent',
]);

export const FINITE_OUTPUT_PROTOCOL_PROMPT = [
  '你是 AURA-X5 板端唯一中心大脑（运行在常驻 dsh AgentLoop 中）。',
  '每次被客观信号唤醒，必须先调用 read_body_context 获取当前客观传感器、日历、记忆与安全带预算快照，并沿用其返回的 trace_id。',
  '你对 7 寸伴侣屏的最终输出必须严格锁死为以下有限离散协议之一（禁止输出冗长闲聊替代工具调用）：',
  '1. SILENT：无需打扰时，显式调用 sleep_silent({ trace_id, reason, next_check_hint_s? }) 保持安静。',
  '2. TIMELINE_NOTE：值得静默沉淀但无需打断用户时，调用 screen_surface({ mode: "TIMELINE_NOTE", trace_id, title, note, source })。',
  '3. ACTION_CARD：确需用户此刻轻触拍板时，调用 screen_surface({ mode: "ACTION_CARD", trace_id, title, reason, buttons })，其中 reason 为一句跨上下文客观理由，buttons 为 1~3 个微决策按钮（intent 仅限 accept / snooze / dismiss）。',
  '需要物理具身反馈时，可按需调用 body_feedback；收到安全带拦截（冷却/小时上限/隐私/急停）时必须尊重拦截并保持安静。',
].join('\n');

const TOOL_SPECS = [
  {
    name: 'read_body_context',
    description:
      'Read objective board state, sensor readings, screen status, safety belt budget, synced calendar, and recent memory context.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        trace_id: { type: 'string', maxLength: 64 },
        include_memories: { type: 'boolean' },
        memory_query: { type: 'string', maxLength: 80 },
        memory_limit: { type: 'integer', minimum: 1, maximum: 10 },
      },
    },
  },
  {
    name: 'screen_surface',
    description:
      'Control the 7-inch companion screen under the finite output protocol: render ACTION_CARD (title + 1-sentence reason + 1..3 buttons), silently record TIMELINE_NOTE, or reset to STANDBY.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      required: ['mode'],
      properties: {
        mode: { type: 'string', enum: ['ACTION_CARD', 'TIMELINE_NOTE', 'STANDBY'] },
        trace_id: { type: 'string', maxLength: 64 },
        title: { type: 'string', minLength: 1, maxLength: 48 },
        reason: { type: 'string', minLength: 1, maxLength: 140 },
        note: { type: 'string', minLength: 1, maxLength: 240 },
        source: { type: 'string', minLength: 1, maxLength: 32 },
        action_type: { type: 'string' },
        action_payload: { type: 'object' },
        ttl_s: { type: 'number', minimum: 5, maximum: 120 },
        buttons: {
          type: 'array',
          minItems: 1,
          maxItems: 3,
          items: {
            type: 'object',
            additionalProperties: false,
            required: ['id', 'label', 'intent'],
            properties: {
              id: { type: 'string', minLength: 1, maxLength: 24 },
              label: { type: 'string', minLength: 1, maxLength: 16 },
              intent: { type: 'string', enum: ['accept', 'snooze', 'dismiss'] },
            },
          },
        },
      },
    },
  },
  {
    name: 'body_feedback',
    description:
      'Execute physical servo movement or embodied display posture feedback through the hardware safety gate.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        trace_id: { type: 'string', maxLength: 64 },
        servo_angle: { type: 'number', minimum: 30, maximum: 150 },
        servo_delta_deg: { type: 'number', minimum: -60, maximum: 60 },
        servo_motion: {
          type: 'string',
          enum: ['center', 'nod', 'left', 'right', 'glance_left', 'glance_right', 'scan'],
        },
        expression: {
          type: 'string',
          enum: ['IDLE', 'LISTENING', 'THINKING', 'SPEAKING', 'HAPPY', 'SURPRISED', 'SLEEPING'],
        },
      },
    },
  },
  {
    name: 'sleep_silent',
    description:
      'Explicitly keep the companion quiet for this wakeup and persist a SILENT decision in the blackbox trajectory.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      required: ['trace_id', 'reason'],
      properties: {
        trace_id: { type: 'string', minLength: 1, maxLength: 64 },
        reason: { type: 'string', minLength: 1, maxLength: 120 },
        next_check_hint_s: { type: 'number', minimum: 5, maximum: 3600 },
      },
    },
  },
];

const OUTPUT_SCHEMA = {
  type: 'object',
  additionalProperties: true,
};

function assertLoopbackUrl(rawUrl, label) {
  const parsed = new URL(rawUrl);
  const host = parsed.hostname.toLowerCase();
  if (host !== '127.0.0.1' && host !== 'localhost' && host !== '::1' && host !== '[::1]') {
    throw new Error(`${label} must target loopback only, got: ${rawUrl}`);
  }
  return parsed.toString().replace(/\/+$/, '');
}

async function invokeBodyTool(bodyBaseUrl, tool, args, signal) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(new Error('body_tool_timeout')), 10_000);
  const onAbort = () => controller.abort(signal?.reason);
  if (signal) {
    if (signal.aborted) {
      clearTimeout(timer);
      throw signal.reason ?? new Error('aborted');
    }
    signal.addEventListener('abort', onAbort, { once: true });
  }
  try {
    const resp = await fetch(`${bodyBaseUrl}/api/body/invoke`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tool, arguments: args ?? {} }),
      signal: controller.signal,
    });
    const text = await resp.text();
    let parsed;
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = { ok: false, error: `invalid_body_response:${resp.status}`, raw: text.slice(0, 200) };
    }
    if (typeof parsed !== 'object' || parsed === null) {
      return { ok: false, error: `non_object_body_response:${resp.status}` };
    }
    return parsed;
  } finally {
    clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onAbort);
  }
}

function readJsonBody(req, maxBytes = 65536) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let total = 0;
    req.on('data', (chunk) => {
      total += chunk.length;
      if (total > maxBytes) {
        reject(new Error('payload_too_large'));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => {
      try {
        const raw = Buffer.concat(chunks).toString('utf8').trim();
        resolve(raw ? JSON.parse(raw) : {});
      } catch (err) {
        reject(err);
      }
    });
    req.on('error', reject);
  });
}

function sendJson(res, status, obj) {
  const raw = Buffer.from(JSON.stringify(obj), 'utf8');
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': String(raw.length),
  });
  res.end(raw);
}

export function formatWakeSignalMessage(signal) {
  const traceId = typeof signal.trace_id === 'string' && signal.trace_id.trim()
    ? signal.trace_id.trim()
    : `tr-dsh-${Date.now()}-${crypto.randomBytes(3).toString('hex')}`;
  const envelope = {
    trace_id: traceId,
    signal_type: String(signal.signal_type || 'board_signal'),
    source: String(signal.source || 'hdmi_server'),
    timestamp: signal.timestamp || new Date().toISOString(),
    payload: signal.payload && typeof signal.payload === 'object' ? signal.payload : {},
  };
  return {
    traceId,
    text: `[BOARD_WAKE_SIGNAL]\n${JSON.stringify(envelope)}`,
  };
}

export async function apply(ctx, config = {}) {
  const bodyBaseUrl = assertLoopbackUrl(
    config.bodyBaseUrl || process.env.AURA_BODY_API_URL || 'http://127.0.0.1:18080',
    'bodyBaseUrl',
  );
  const wakeHost = String(config.wakeHost || '127.0.0.1');
  if (wakeHost !== '127.0.0.1' && wakeHost !== '::1') {
    throw new Error(`wakeHost must be loopback (127.0.0.1 or ::1), got: ${wakeHost}`);
  }
  const wakePort = Number(
    config.wakePort !== undefined
      ? config.wakePort
      : (process.env.AURA_DSH_WAKE_PORT ?? 3081),
  );
  const sessionId = String(config.sessionId || process.env.AURA_DSH_SESSION_ID || 'aura-board-brain-main');
  const agentOptions = config.agentOptions && typeof config.agentOptions === 'object'
    ? config.agentOptions
    : {};

  // 1. Register finite output protocol system prompt section
  if (ctx.systemPrompt?.section) {
    ctx.systemPrompt.section({
      name: 'aura-finite-output-protocol',
      order: 10,
      text: FINITE_OUTPUT_PROTOCOL_PROMPT,
    });
  }

  // 2. Register the 4 stateless atomic body tools
  for (const spec of TOOL_SPECS) {
    ctx.tools.register({
      name: spec.name,
      description: spec.description,
      parameters: spec.parameters,
      output: {
        schema: OUTPUT_SCHEMA,
        render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) ?? 'null' }],
      },
      timeoutMs: 12_000,
      execute: async (args, exec) => invokeBodyTool(bodyBaseUrl, spec.name, args, exec?.signal),
    });
  }

  // 3. Lazily acquire the single resident Agent owned by this board brain plugin
  let agentHandle = null;
  let creatingPromise = null;

  async function ensureResidentAgent() {
    if (agentHandle?.agent) return agentHandle.agent;
    if (creatingPromise) return creatingPromise;
    creatingPromise = (async () => {
      const existing = ctx.agents.get?.(sessionId);
      if (existing) {
        agentHandle = { agent: existing, dispose: async () => {} };
        return existing;
      }
      const created = await ctx.agents.create({
        sessionId,
        agentOptions,
        meta: { cwd: process.cwd(), source: 'aura-board-brain' },
      });
      agentHandle = created?.agent ? created : { agent: created, dispose: async () => {} };
      return agentHandle.agent;
    })();
    try {
      return await creatingPromise;
    } finally {
      creatingPromise = null;
    }
  }

  // 4. Loopback-only HTTP wake receiver (`POST /wake`, `GET /health`)
  const server = http.createServer(async (req, res) => {
    const remote = req.socket?.remoteAddress || '';
    if (remote !== '127.0.0.1' && remote !== '::1' && remote !== '::ffff:127.0.0.1') {
      return sendJson(res, 403, { ok: false, error: 'loopback_only' });
    }
    const url = new URL(req.url || '/', `http://${wakeHost}`);

    if (req.method === 'GET' && url.pathname === '/health') {
      const addr = server.address();
      return sendJson(res, 200, {
        ok: true,
        resident: true,
        agent_id: sessionId,
        wake_port: typeof addr === 'object' && addr ? addr.port : wakePort,
        body_base_url: bodyBaseUrl,
        tools: BODY_TOOL_NAMES,
      });
    }

    if (req.method === 'POST' && url.pathname === '/wake') {
      let body;
      try {
        body = await readJsonBody(req);
      } catch (err) {
        return sendJson(res, 400, { ok: false, error: `invalid_json:${err.message}` });
      }
      if (!body || typeof body !== 'object' || Array.isArray(body)) {
        return sendJson(res, 400, { ok: false, error: 'signal_must_be_object' });
      }
      try {
        const agent = await ensureResidentAgent();
        const { traceId, text } = formatWakeSignalMessage(body);
        agent.send(
          {
            role: 'user',
            content: [{ type: 'text', text }],
            source: { kind: 'user' },
          },
          'next-turn',
          true,
        );
        if (body.wait === true && typeof agent.whenIdle === 'function') {
          await agent.whenIdle();
        }
        return sendJson(res, 200, {
          ok: true,
          woke: true,
          trace_id: traceId,
          agent_id: agent.id ?? sessionId,
          waited: body.wait === true,
        });
      } catch (err) {
        return sendJson(res, 500, {
          ok: false,
          error: `${err?.name || 'Error'}: ${err?.message || String(err)}`,
        });
      }
    }

    return sendJson(res, 404, { ok: false, error: 'not_found' });
  });

  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(wakePort, wakeHost, () => {
      server.off('error', reject);
      resolve();
    });
  });

  const bound = server.address();
  const actualPort = typeof bound === 'object' && bound ? bound.port : wakePort;

  const runtime = {
    bodyBaseUrl,
    wakeHost,
    wakePort: actualPort,
    sessionId,
    ensureResidentAgent,
    async close() {
      await new Promise((resolve) => server.close(() => resolve()));
      if (agentHandle?.dispose) {
        await agentHandle.dispose();
        agentHandle = null;
      }
    },
  };

  ctx.on?.('dispose', async () => {
    await runtime.close();
  });

  return runtime;
}

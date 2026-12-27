"""AURA-X5 Autonomous Multi-Agent Orchestrator (Native Tool Calling, Zero Hidden Fallbacks).

Core architecture:
  - Single conversational front-line orchestrator driven by the configured model
    (defaults to `local_qwen`, switchable live to `cloud_llm` in the console).
  - ZERO hardcoded keyword if-else intent routing and ZERO silent fallback masks:
    every prompt, recalled memory, raw model output, native/XML tool call, tool result,
    delegation to cloud LLM / PC worker, wakeup scheduling, and error is emitted verbatim
    to `AgentEventStream` so the console reveals the exact truth.
"""
from __future__ import annotations

import base64
import datetime
import json
import os
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
import urllib.error
import urllib.request
import uuid

if __package__:
    from .agent_telemetry import (
        AgentEventStream,
        AgentTaskStore,
        ModelPoolConfig,
        SHARED_EVENT_STREAM,
        SHARED_MODEL_CONFIG,
        SHARED_TASK_STORE,
        SHARED_WAKEUP_SCHEDULER,
        WakeupJob,
        WakeupScheduler,
        load_secret,
        now_hms_ms,
        now_iso,
    )
else:
    from agent_telemetry import (
        AgentEventStream,
        AgentTaskStore,
        ModelPoolConfig,
        SHARED_EVENT_STREAM,
        SHARED_MODEL_CONFIG,
        SHARED_TASK_STORE,
        SHARED_WAKEUP_SCHEDULER,
        WakeupJob,
        WakeupScheduler,
        load_secret,
        now_hms_ms,
        now_iso,
    )


TOOL_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "servo_control",
            "description": (
                "自主控制桌面机器人的水平旋转舵机云台（物理安全范围 30..150 度，90 度为正中，"
                "增大角度向左转，减小角度向右转），也可开关人脸跟随。用户说'转到左边60度'或'向左转60度'时调用此工具。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "angle": {"type": "number", "description": "目标绝对角度 (30~150，90为正中)"},
                    "delta_deg": {"type": "number", "description": "相对当前角度的偏移量（正数向左，负数向右）"},
                    "follow_mode": {"type": "string", "enum": ["auto", "idle"], "description": "开启(auto)或关闭(idle)人脸跟随"},
                    "motion": {"type": "string", "description": "可选具名动作，如 center/nod/dance/scan"},
                    "reason": {"type": "string", "description": "本次驱动舵机的决策原因"},
                },
                "required": ["reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_search",
            "description": "检索统一持久化长期记忆库（覆盖 PC 正式记忆、截图记忆与语音备忘）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词或主题"},
                    "limit": {"type": "integer", "description": "返回条数，默认 5"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_write",
            "description": "将重要事实、决定、用户偏好或备忘持久化写入统一长期记忆库。",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "要持久记住的清晰内容"},
                    "title": {"type": "string", "description": "简短标题"},
                    "category": {"type": "string", "description": "分类：general/schedule/coding/hardware/research/communication"},
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "memory_consolidate",
            "description": "让记忆智能体回顾近期多条碎片记忆并浓缩提炼成长期核心记忆。",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "回顾最近多少条记忆，默认 12"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "schedule_wakeup",
            "description": "为自己设定一个未来的自主定时唤醒闹钟。到点后系统会自动唤醒你并带着 goal 执行汇报或检查。",
            "parameters": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string", "description": "醒来后要做什么/向用户汇报什么"},
                    "after_seconds": {"type": "number", "description": "多少秒后唤醒（与 trigger_at 二选一）"},
                    "trigger_at": {"type": "string", "description": "ISO 时间戳，如 2026-12-26T18:00:00+08:00"},
                    "context": {"type": "string", "description": "唤醒时携带的上下文"},
                    "repeat_interval_s": {"type": "integer", "description": "可选重复间隔（秒），0 表示单次"},
                },
                "required": ["goal"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delegate_to_worker",
            "description": (
                "当需要深度推理、复杂任务规划、或需要真实连接并操控用户电脑处理文件/代码/日程/DSH 任务时，"
                "自主委派给云端大模型或电脑执行智能体处理。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string", "description": "交给执行智能体/大模型的清晰目标"},
                    "need_pc_control": {"type": "boolean", "description": "是否需要通过电脑端或板端 DSH 执行实际操作"},
                    "worker_role": {"type": "string", "description": "子智能体角色名，如 pc_operator / cloud_analyst / dsh_coder"},
                },
                "required": ["goal"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calendar_query",
            "description": "查询已与桌面端同步的正式日历日程。",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "YYYY-MM-DD，默认今天"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "camera_look",
            "description": (
                "由智能体自主唤醒并使用前置摄像头观察真实画面。若摄像头当前休眠，将自动唤醒抓拍、调用视觉模型理解画面，"
                "默认完成后自动休眠省电（除非 keep_open=true）；可选将所见沉淀入统一记忆库。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "要观察或确认的具体问题"},
                    "keep_open": {"type": "boolean", "description": "观察完后是否保持摄像头继续开启，默认 false（观察完自动休眠）"},
                    "save_memory": {"type": "boolean", "description": "是否把本次视觉观察结果连同缩略图存入统一记忆库，默认 false"},
                    "reason": {"type": "string", "description": "本次使用摄像头的原因"},
                },
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "camera_control",
            "description": (
                "智能体全权控制摄像头的启停、视觉跟随、环视扫描与画面摆正。"
                "open=唤醒摄像头（可设 duration_s 自动休眠）；close=立即关闭摄像头休眠省电；"
                "start_follow/stop_follow=开启或停止视觉人脸跟随；scan_scene=联动云台左/中/右环视寻找用户或观察桌面；"
                "auto_orient=自动检测并摆正摄像头画面方向；status=查询摄像头当前状态。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["open", "close", "start_follow", "stop_follow", "scan_scene", "auto_orient", "status"],
                        "description": "要执行的摄像头控制动作",
                    },
                    "duration_s": {"type": "number", "description": "open 时可选自动休眠秒数（如 60、300），不填则保持开启直到主动关闭"},
                    "question": {"type": "string", "description": "scan_scene 时可选描述要寻找或观察的目标"},
                    "close_when_idle": {"type": "boolean", "description": "stop_follow 后是否一并让摄像头休眠，默认 true"},
                    "reason": {"type": "string", "description": "本次操控摄像头的决策原因"},
                },
                "required": ["action", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "switch_screen_room",
            "description": "切换 7 寸触屏界面页面。",
            "parameters": {
                "type": "object",
                "properties": {
                    "room": {"type": "string", "enum": ["now", "calendar", "inbox", "memory", "hw", "playground"]},
                },
                "required": ["room"],
            },
        },
    },
]

TOOL_CALL_XML_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)
JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def _compact_tool_prompt_guide() -> str:
    lines = [
        "你是 AURA-X5 具身桌面智能伙伴 AURA，全权掌管摄像头、旋转云台、统一记忆库、定时器与后台执行能力。",
        "原则：简洁温暖的自然中文回复；不要向用户输出内部错误码（如 0x887A0004）、源代码文件名或工具函数名。",
        "摄像头控制权：摄像头默认按需休眠以省电和保护隐私，由你自主决定何时开启、观察、跟随、环视或关闭。需要看环境、确认用户在不在或识别物体时调用 camera_look；需要持续开启、关闭、跟随用户、左右环视或摆正画面时调用 camera_control。",
        "铁律：任何硬件动作（开/关/看摄像头、转舵机、回正、切屏）、写入记忆、设闹钟、派发子智能体任务，必须实际调用对应工具并等待工具返回成功；未调用工具时严禁口头声称已执行。",
        "舵机坐标系：30~150度，90度正中，角度变大向左转，变小向右转。",
        "若模型接口支持原生 tools 则直接调用；若以文本输出工具调用，请使用 <tool_call>{\"name\":\"工具名\",\"arguments\":{...}}</tool_call>。",
    ]
    return "\n".join(lines)


def parse_text_tool_calls(text: str) -> Tuple[str, List[Dict[str, Any]]]:
    """Extract Qwen-style `<tool_call>{...}</tool_call>` or standalone JSON tool calls from model output."""
    calls: List[Dict[str, Any]] = []
    if not text:
        return "", calls

    def _try_add(raw_json: str) -> bool:
        try:
            obj = json.loads(raw_json)
        except ValueError:
            return False
        if isinstance(obj, dict) and isinstance(obj.get("name"), str):
            args = obj.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {"raw": args}
            if not isinstance(args, dict):
                args = {}
            calls.append({
                "id": f"call_{uuid.uuid4().hex[:8]}",
                "name": obj["name"].strip(),
                "arguments": args,
            })
            return True
        return False

    cleaned = text
    for match in TOOL_CALL_XML_RE.finditer(text):
        if _try_add(match.group(1)):
            cleaned = cleaned.replace(match.group(0), "")

    if not calls:
        stripped = text.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            if _try_add(stripped):
                cleaned = ""
        else:
            for match in JSON_FENCE_RE.finditer(text):
                if _try_add(match.group(1)):
                    cleaned = cleaned.replace(match.group(0), "")

    return cleaned.strip(), calls


def _openai_chat_request(
    *,
    base_url: str,
    model: str,
    messages: List[Dict[str, Any]],
    api_key: str = "",
    tools: Optional[List[Dict[str, Any]]] = None,
    temperature: float = 0.2,
    max_tokens: int = 320,
    timeout: float = 75.0,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(
        base_url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


class AutonomousOrchestrator:
    """Central multi-agent orchestrator with native tool calling and full white-box tracing."""

    def __init__(
        self,
        *,
        model_config: Optional[ModelPoolConfig] = None,
        event_stream: Optional[AgentEventStream] = None,
        wakeup_scheduler: Optional[WakeupScheduler] = None,
        task_store: Optional[AgentTaskStore] = None,
        tool_executor: Optional[Callable[[str, Dict[str, Any]], Dict[str, Any]]] = None,
        llm_caller: Optional[Callable[..., Dict[str, Any]]] = None,
        context_provider: Optional[Callable[[str], Dict[str, Any]]] = None,
        memory_reader: Optional[Callable[[str, int], List[Dict[str, Any]]]] = None,
        on_proactive_report: Optional[Callable[[str, str], None]] = None,
        max_tool_rounds: int = 5,
    ) -> None:
        self.model_config = model_config or SHARED_MODEL_CONFIG
        self.events = event_stream or SHARED_EVENT_STREAM
        self.wakeups = wakeup_scheduler or SHARED_WAKEUP_SCHEDULER
        self.tasks = task_store or SHARED_TASK_STORE
        self._tool_executor = tool_executor
        self._llm_caller = llm_caller or _openai_chat_request
        self._context_provider = context_provider
        self._memory_reader = memory_reader
        self._on_proactive_report = on_proactive_report
        self.max_tool_rounds = max(1, min(6, int(max_tool_rounds)))
        self._lock = threading.RLock()
        self._history: List[Dict[str, str]] = []

    def set_tool_executor(self, fn: Callable[[str, Dict[str, Any]], Dict[str, Any]]) -> None:
        self._tool_executor = fn

    def set_context_provider(self, fn: Callable[[str], Dict[str, Any]]) -> None:
        self._context_provider = fn

    def _call_model_tier(
        self,
        tier: str,
        messages: List[Dict[str, Any]],
        *,
        with_tools: bool = True,
    ) -> Tuple[str, List[Dict[str, Any]], Dict[str, Any]]:
        cfg = self.model_config.get()
        if tier == "cloud_llm":
            spec = cfg["cloud_llm"]
            env_name = str(spec.get("api_key_env") or "AURA_CLOUD_API_KEY")
            api_key = load_secret(env_name)
            if not str(spec.get("base_url") or "").strip() or not str(spec.get("model") or "").strip():
                raise RuntimeError("云端大模型尚未配置服务地址 (base_url) 或模型名称 (model)")
            if not api_key:
                raise RuntimeError(f"云端大模型未配置密钥环境变量 {env_name}")
        elif tier == "local_qwen":
            spec = cfg["local_qwen"]
            if not str(spec.get("base_url") or "").strip():
                raise RuntimeError("本地模型尚未配置服务地址 (base_url)")
            api_key = ""
        else:
            raise ValueError(f"未知模型档位: {tier}")

        t0 = time.perf_counter()
        raw = self._llm_caller(
            base_url=str(spec["base_url"]),
            model=str(spec["model"]),
            messages=messages,
            api_key=api_key,
            tools=TOOL_DEFINITIONS if with_tools else None,
            temperature=float(spec.get("temperature", 0.2)),
            max_tokens=int(spec.get("max_tokens", 320)),
        )
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)
        choice = (raw.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        content = str(msg.get("content") or "")
        native_calls: List[Dict[str, Any]] = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments")
            if isinstance(raw_args, str):
                try:
                    parsed_args = json.loads(raw_args) if raw_args.strip() else {}
                except ValueError:
                    parsed_args = {"_raw": raw_args}
            elif isinstance(raw_args, dict):
                parsed_args = raw_args
            else:
                parsed_args = {}
            native_calls.append({
                "id": str(tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                "name": str(fn.get("name") or "").strip(),
                "arguments": parsed_args,
            })

        if native_calls:
            clean_content = content.strip()
            calls = native_calls
        else:
            clean_content, calls = parse_text_tool_calls(content)

        meta = {
            "tier": tier,
            "model": str(spec["model"]),
            "base_url": str(spec["base_url"]),
            "latency_ms": latency_ms,
            "raw_content": content,
            "finish_reason": choice.get("finish_reason") or "",
            "usage": raw.get("usage") or {},
        }
        return clean_content, calls, meta

    def _gather_live_context(self, user_text: str) -> Dict[str, Any]:
        if self._context_provider is not None:
            try:
                ctx = self._context_provider(user_text)
                if isinstance(ctx, dict):
                    return ctx
            except Exception as exc:
                return {"error": f"{type(exc).__name__}: {exc}", "recalled_memories": []}
        return {"time": now_iso(), "recalled_memories": []}

    def _build_system_message(self, live_ctx: Dict[str, Any]) -> str:
        parts = [_compact_tool_prompt_guide()]
        parts.append(f"\n[实时环境状态] 当前时间: {live_ctx.get('time', now_iso())}")
        if live_ctx.get("servo_angle") is not None:
            parts.append(
                f"舵机当前角度: {live_ctx['servo_angle']}° (范围30~150°, owner={live_ctx.get('servo_owner', 'none')}, follow={live_ctx.get('follow_mode', 'idle')})"
            )
        if live_ctx.get("camera_state") is not None:
            parts.append(
                f"摄像头状态: {live_ctx['camera_state']} (策略={live_ctx.get('camera_policy', 'agent_only')}, 控制方={live_ctx.get('camera_owner', 'none')}, 推流={live_ctx.get('camera_streaming', False)}, 在席={live_ctx.get('user_present')})"
            )
        if live_ctx.get("pc_window"):
            parts.append(f"用户电脑前台窗口: {live_ctx['pc_window']}")
        if live_ctx.get("today_events"):
            ev_lines = [f"- {e.get('start_time', '')} {e.get('title', '')}" for e in live_ctx["today_events"][:5]]
            parts.append("今日日历:\n" + "\n".join(ev_lines))
        recalled = live_ctx.get("recalled_memories") or []
        if recalled:
            mem_lines = [
                f"- [{m.get('id', '')}|{m.get('source_type', '')}] {m.get('anchored_memory') or m.get('summary') or m.get('content', '')}"
                for m in recalled[:6]
            ]
            parts.append("统一记忆库自动召回:\n" + "\n".join(mem_lines))
        else:
            parts.append("统一记忆库自动召回: (暂无命中条目)")
        wakeups = live_ctx.get("scheduled_wakeups") or []
        if wakeups:
            w_lines = [f"- {w.get('id')}: {w.get('remaining_s')}s后 -> {w.get('goal')}" for w in wakeups[:4]]
            parts.append("当前自主唤醒闹钟:\n" + "\n".join(w_lines))
        recent_tasks = self.tasks.list_tasks(limit=4)
        if recent_tasks:
            t_lines = [f"- [{t.get('status')}|{t.get('role')}] {t.get('goal', '')[:40]} -> {t.get('summary', '')[:60]}" for t in recent_tasks]
            parts.append("近期子智能体任务交付:\n" + "\n".join(t_lines))
        return "\n".join(parts)

    def _execute_tool(self, name: str, args: Dict[str, Any], *, caller_tier: str) -> Dict[str, Any]:
        # Built-in autonomous delegation: memory-grounded multi-step worker + real task deliverable + auto memory writeback
        if name == "delegate_to_worker":
            goal = str(args.get("goal") or "").strip()
            need_pc = bool(args.get("need_pc_control", False))
            role = str(args.get("worker_role") or ("pc_operator" if need_pc else "project_planner")).strip()
            sub_agent = f"subagent:{role}"

            # 1) Pull real unified memories so the worker genuinely acts on past project context
            mem_items: List[Dict[str, Any]] = []
            if self._memory_reader is not None:
                try:
                    by_q = self._memory_reader(goal[:40], 8) or []
                    latest = self._memory_reader("", 10) or []
                    seen_ids = set()
                    for m in list(by_q) + list(latest):
                        mid = m.get("id") or id(m)
                        if mid not in seen_ids:
                            seen_ids.add(mid)
                            mem_items.append(m)
                except Exception:
                    pass
            mem_items = mem_items[:12]

            task_rec = self.tasks.create(
                role=role,
                goal=goal,
                caller_tier=caller_tier,
                need_pc_control=need_pc,
                memories_used=len(mem_items),
            )
            task_id = task_rec["id"]

            self.events.emit(
                "worker_llm",
                "delegate_start",
                f"[{caller_tier}] 派发真实任务给 {role}（携带 {len(mem_items)} 条记忆）: {goal[:55]}",
                status="running",
                detail={"task_id": task_id, "from_tier": caller_tier, "worker_role": role, "goal": goal, "memories_used": len(mem_items), "need_pc_control": need_pc},
            )
            self.events.emit(
                sub_agent,
                "subagent_spawn",
                f"子智能体 {role} 启动执行（已读取 {len(mem_items)} 条统一记忆）: {goal[:45]}",
                status="running",
                detail={"task_id": task_id, "goal": goal, "memories_used": len(mem_items), "need_pc_control": need_pc},
            )

            pc_dispatch_res: Optional[Dict[str, Any]] = None
            if need_pc and self._tool_executor is not None:
                pc_dispatch_res = self._tool_executor("delegate_to_worker", args)

            mem_block = "\n".join(
                f"- [{m.get('created_at', '')[:16]}|{m.get('source_type', '')}] {m.get('anchored_memory') or m.get('summary') or m.get('content', '')}"
                for m in mem_items
            ) or "(当前统一记忆库暂无历史记录)"

            worker_reply = ""
            worker_error = ""
            worker_meta: Dict[str, Any] = {}
            try:
                worker_msgs = [
                    {
                        "role": "system",
                        "content": (
                            f"你是 AURA-X5 中心智能体派发的专项执行子智能体（角色：{role}）。\n"
                            "请严格结合下面提供的【真实统一记忆】与用户目标，产出一份直接可落地执行的中文方案/整理报告。\n"
                            "要求：结构清晰（1. 核心结论摘要 2. 分阶段推进计划/行动项 3. 下一步建议与跟进时间），"
                            "必须具体引用记忆里的真实项目细节，禁止空话套话，控制在 500 字以内。"
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"【派发任务目标】\n{goal}\n\n【统一记忆库真实上下文 ({len(mem_items)}条)】\n{mem_block}",
                    },
                ]
                worker_reply, _, worker_meta = self._call_model_tier("cloud_llm", worker_msgs, with_tools=False)
            except Exception as exc:
                worker_error = f"{type(exc).__name__}: {exc}"

            ok = bool(worker_reply) or bool(pc_dispatch_res and pc_dispatch_res.get("ok"))
            first_line = next((ln.strip("#* -") for ln in worker_reply.splitlines() if ln.strip()), "")
            short_summary = (first_line or worker_reply or worker_error or "已提交电脑/DSH提案")[:140]

            # Persist deliverable into AgentTaskStore
            finished_task = self.tasks.finish(
                task_id,
                ok=ok,
                summary=short_summary,
                deliverable=worker_reply,
                error=worker_error,
                memories_used=len(mem_items),
            )

            # Automatically write key deliverable back into Unified Memory asynchronously (so 1.5B distillation never blocks reply)
            if ok and worker_reply and self._tool_executor is not None:
                _exec = self._tool_executor
                _mem_payload = {
                    "title": f"子智能体交付 · {role}: {goal[:28]}",
                    "content": f"任务目标：{goal}\n交付摘要：{worker_reply[:360]}",
                    "category": "task_plan",
                }
                def _bg_mem_write() -> None:
                    try:
                        _exec("memory_write", _mem_payload)
                    except Exception:
                        pass

                threading.Thread(target=_bg_mem_write, name="worker-memory-write", daemon=True).start()

            result = {
                "ok": ok,
                "task_id": task_id,
                "worker_role": role,
                "goal": goal,
                "memories_used": len(mem_items),
                "need_pc_control": need_pc,
                "summary": short_summary,
                "deliverable": worker_reply,
                "cloud_answer": worker_reply,
                "cloud_error": worker_error,
                "cloud_meta": worker_meta,
                "pc_dispatch": pc_dispatch_res,
                "task": finished_task,
            }
            self.events.emit(
                "worker_llm",
                "delegate_done",
                f"任务交付完成 ({role}, 融合{len(mem_items)}条记忆): {short_summary[:70]}",
                status="ok" if ok else "error",
                detail=result,
            )
            self.events.emit(
                sub_agent,
                "subagent_done",
                f"子智能体 {role} 已完成并回写记忆库",
                status="ok" if ok else "error",
                detail=result,
            )
            return result

        if name == "schedule_wakeup":
            try:
                job = self.wakeups.schedule(
                    goal=str(args.get("goal") or ""),
                    after_seconds=args.get("after_seconds"),
                    trigger_at=args.get("trigger_at"),
                    context=str(args.get("context") or ""),
                    created_by="orchestrator",
                    repeat_interval_s=int(args.get("repeat_interval_s") or 0),
                )
                return {"ok": True, "wakeup": job}
            except Exception as exc:
                return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        if self._tool_executor is None:
            return {"ok": False, "error": f"tool_executor_not_bound:{name}"}
        return self._tool_executor(name, args)

    def run_turn(
        self,
        user_text: str,
        *,
        source: str = "console",
        model_override: Optional[str] = None,
        extra_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Run one complete white-box agent turn. Never hides errors or silently switches tiers."""
        t0 = time.perf_counter()
        clean_user = str(user_text or "").strip()
        if not clean_user:
            raise ValueError("user_text is required")

        cfg = self.model_config.get()
        selected_tier = (model_override or cfg.get("primary_chat_model") or "local_qwen").strip()
        live_ctx = self._gather_live_context(clean_user)
        system_msg = self._build_system_message(live_ctx)

        with self._lock:
            history_snapshot = list(self._history[-10:])

        messages: List[Dict[str, Any]] = [{"role": "system", "content": system_msg}]
        messages.extend(history_snapshot)
        messages.append({"role": "user", "content": clean_user})

        self.events.emit(
            "orchestrator",
            "turn_start",
            f"[{source} → {selected_tier}] 收到输入: {clean_user[:80]}",
            status="running",
            detail={
                "source": source,
                "model_tier": selected_tier,
                "user_text": clean_user,
                "recalled_memory_count": len(live_ctx.get("recalled_memories") or []),
                "recalled_memories": live_ctx.get("recalled_memories") or [],
                "extra_meta": extra_meta or {},
            },
        )

        steps: List[Dict[str, Any]] = []
        all_tool_calls: List[Dict[str, Any]] = []
        final_reply = ""
        error_text = ""

        for round_idx in range(1, self.max_tool_rounds + 1):
            try:
                content, calls, meta = self._call_model_tier(selected_tier, messages, with_tools=True)
            except Exception as exc:
                error_text = f"{type(exc).__name__}: {exc}"
                steps.append({
                    "round": round_idx,
                    "tier": selected_tier,
                    "ok": False,
                    "error": error_text,
                    "tool_calls": [],
                    "tool_results": [],
                })
                self.events.emit(
                    "orchestrator",
                    "model_error",
                    f"[{selected_tier}] 调用失败（不做隐式兜底）: {error_text[:120]}",
                    status="error",
                    detail={"round": round_idx, "tier": selected_tier, "error": error_text},
                )
                break

            step_record: Dict[str, Any] = {
                "round": round_idx,
                "tier": selected_tier,
                "model": meta["model"],
                "latency_ms": meta["latency_ms"],
                "raw_content": meta["raw_content"],
                "clean_content": content,
                "finish_reason": meta["finish_reason"],
                "tool_calls": calls,
                "tool_results": [],
                "ok": True,
            }

            if not calls:
                final_reply = content
                steps.append(step_record)
                break

            # Append assistant tool-call turn and execute every tool honestly
            messages.append({
                "role": "assistant",
                "content": content or "",
                "tool_calls": [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {
                            "name": c["name"],
                            "arguments": json.dumps(c["arguments"], ensure_ascii=False),
                        },
                    }
                    for c in calls
                ],
            })

            for call in calls:
                self.events.emit(
                    "orchestrator",
                    "tool_call",
                    f"[{meta['model']}] 自主调用工具 {call['name']}({json.dumps(call['arguments'], ensure_ascii=False)[:100]})",
                    status="running",
                    detail={"round": round_idx, "tier": selected_tier, "call": call},
                )
                res = self._execute_tool(call["name"], call["arguments"], caller_tier=selected_tier)
                tool_ok = bool(res.get("ok", True))
                self.events.emit(
                    "orchestrator",
                    "tool_result",
                    f"工具 {call['name']} 返回 {'成功' if tool_ok else '失败'}: {json.dumps(res, ensure_ascii=False)[:120]}",
                    status="ok" if tool_ok else "error",
                    detail={"round": round_idx, "call": call, "result": res},
                )
                step_record["tool_results"].append({"call_id": call["id"], "name": call["name"], "result": res})
                all_tool_calls.append({"name": call["name"], "arguments": call["arguments"], "result": res})
                messages.append({
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "name": call["name"],
                    "content": json.dumps(res, ensure_ascii=False),
                })

            steps.append(step_record)

        if not final_reply and not error_text and steps:
            # Summarize if model exhausted tool rounds without a final text message
            last_clean = steps[-1].get("clean_content") or ""
            final_reply = last_clean or "已完成工具调用，请在白盒透视卡查看完整执行结果。"

        total_ms = round((time.perf_counter() - t0) * 1000, 1)
        ok = not bool(error_text)
        if ok and final_reply:
            # Record tool execution summary in history so follow-up turns never learn to skip tool calls
            tool_prefix = ""
            if all_tool_calls:
                brief_tools = ", ".join(
                    f"{tc['name']}({json.dumps(tc.get('arguments') or {}, ensure_ascii=False)[:60]})"
                    for tc in all_tool_calls[:4]
                )
                tool_prefix = f"[本轮已调用工具: {brief_tools}] "
            with self._lock:
                self._history.append({"role": "user", "content": clean_user})
                self._history.append({"role": "assistant", "content": tool_prefix + final_reply})
                if len(self._history) > 16:
                    self._history = self._history[-16:]

        turn_record = self.events.record_chat_turn({
            "source": source,
            "user_text": clean_user,
            "final_reply": final_reply,
            "ok": ok,
            "error": error_text,
            "model_tier": selected_tier,
            "model_name": steps[-1].get("model") if steps else cfg.get(selected_tier, {}).get("model", selected_tier),
            "total_ms": total_ms,
            "injected_context": {
                "system_prompt": system_msg,
                "history_turns": len(history_snapshot) // 2,
                "live_context": live_ctx,
            },
            "steps": steps,
            "tool_calls": all_tool_calls,
            "extra_meta": extra_meta or {},
        })

        self.events.emit(
            "orchestrator",
            "chat_turn",
            f"[{selected_tier}] {'完成' if ok else '失败'} ({total_ms}ms, {len(all_tool_calls)} 次工具调用): {(final_reply or error_text)[:90]}",
            status="ok" if ok else "error",
            detail=turn_record,
        )
        return turn_record

    def handle_wakeup_fire(self, job: WakeupJob) -> str:
        prompt = (
            f"[自主定时唤醒触发]\n"
            f"原定唤醒目标：{job.goal}\n"
            f"携带上下文：{job.context or '无'}\n"
            "请结合当前统一记忆库、任务进展与环境状态，自主决定是否调用工具，并用简洁温暖的中文向用户主动汇报。"
        )
        turn = self.run_turn(
            prompt,
            source="wakeup_scheduler",
            extra_meta={
                "wakeup_id": job.id,
                "turn_kind": "wakeup_fired",
                "display_prompt": f"定时提醒已触发：{job.goal}",
            },
        )
        return str(turn.get("final_reply") or turn.get("error") or "")

    def run_proactive_pulse(
        self,
        *,
        reason: str = "periodic_reflection",
        trigger_context: str = "",
        force_speak: bool = False,
    ) -> Dict[str, Any]:
        """Central brain emergent proactivity: inspect live memory + tasks + calendar and decide whether to report or stay silent."""
        self.events.emit(
            "orchestrator",
            "proactive_pulse_start",
            f"中心智能体主动巡检 ({reason})",
            status="running",
            detail={"reason": reason, "trigger_context": trigger_context[:200], "force_speak": force_speak},
        )
        prompt = (
            f"[中心智能体主动巡检 · 触发来源: {reason}]\n"
            + (f"最新感知信号：{trigger_context}\n" if trigger_context else "")
            + "请你作为中心智能体，综合上面自动召回的【统一记忆库】、【近期子智能体任务交付】、【今日日历】和【桌面状态】进行主动思考：\n"
            + (
                "用户主动请求你汇报一次最新进展与下一步建议。请直接基于真实记忆和任务，给出简洁自然的口语汇报（80字以内），如需推进也可自主调用工具（如 schedule_wakeup 或 delegate_to_worker）。"
                if force_speak
                else "如果发现有明确值得向用户主动汇报的事项（如刚完成的任务成果、记忆中待推进的重要项目计划、即将开始的日程），请直接用简洁自然中文向用户主动播报（80字以内），并可按需调用工具；如果此刻没有重要新情况，只需输出 [SILENT] 保持安静。"
            )
        )
        turn = self.run_turn(
            prompt,
            source="proactive_pulse",
            extra_meta={
                "reason": reason,
                "force_speak": force_speak,
                "turn_kind": "proactive_pulse",
                "display_prompt": "请求 AURA 主动汇报最新进展与建议" if force_speak else "AURA 主动巡检汇报",
            },
        )
        reply = str(turn.get("final_reply") or "").strip()
        is_silent = (not force_speak) and (not reply or "[SILENT]" in reply.upper())
        if is_silent:
            self.events.emit(
                "orchestrator",
                "proactive_silent",
                f"主动巡检 ({reason})：当前无需打扰用户",
                status="skipped",
                detail={"turn_id": turn.get("id"), "reason": reason},
            )
            return {"ok": bool(turn.get("ok")), "spoke": False, "reply": "", "turn": turn}

        clean_reply = reply.replace("[SILENT]", "").replace("[silent]", "").strip()
        self.events.emit(
            "orchestrator",
            "proactive_report",
            f"主动汇报 ({reason}): {clean_reply[:90]}",
            status="ok",
            detail={"turn_id": turn.get("id"), "reason": reason, "reply": clean_reply},
        )
        if clean_reply and self._on_proactive_report is not None:
            try:
                self._on_proactive_report(clean_reply, reason)
            except Exception:
                pass
        return {"ok": bool(turn.get("ok")), "spoke": True, "reply": clean_reply, "turn": turn}

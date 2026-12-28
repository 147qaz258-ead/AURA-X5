"""AURA-X5 Board Telemetry Hub & Resident DSH Wake Bridge for hdmi_server.py.

Keeps hdmi_server.py lean (under guardrail line limits) while exposing:
  - /api/agent/overview      : unified hardware/telemetry snapshot (resident_dsh, system1_gate, blackbox traces, events, wakeups, servo/camera trace)
  - /api/agent/traces        : read-only blackbox_traces.jsonl query for desktop console closed-loop timeline
  - /api/telemetry/live      : unified real-time hardware, sensor, resident dsh (:3081), and optional System 1 (:18083) telemetry
  - /api/agent/events        : incremental white-box event feed
  - /api/agent/turns         : recorded event/turn log
  - /api/agent/chat          : forwards user input to board-resident dsh /wake
  - /api/agent/proactive_pulse : forwards proactive pulse signal to board-resident dsh /wake
  - /api/agent/models        : inspect/update board configuration (servo/camera policy)
  - /api/agent/event         : ingest real events from voice_service / memory_agent / PC daemon
  - /api/agent/wakeups       : inspect/schedule/cancel wakeups (fires forward to resident dsh /wake)
  - /api/servo/trace         : full ServoController trigger trace
  - /api/memory/ingest       : trigger Memory Agent distillation (with optional real thumbnail)
  - /api/memory/consolidate  : trigger Memory Agent review & consolidation
  - /api/memory/sync_from_pc : push confirmed PC memories into board unified memory store
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qs, urlparse
import urllib.request

if __package__:
    from .agent_telemetry import (
        AgentEventStream,
        ModelPoolConfig,
        SHARED_EVENT_STREAM,
        SHARED_MODEL_CONFIG,
        SHARED_TASK_STORE,
        SHARED_WAKEUP_SCHEDULER,
        WakeupScheduler,
        load_secret,
        save_secret,
    )
    from .blackbox_trace import BlackboxTraceLogger
    from .body_tools import BODY_TOOL_NAMES, DEFAULT_DSH_WAKE_URL, notify_dsh_wake, send_dsh_wake_sync
    from .discovery_beacon import PairingCodeManager
    from .kiosk_state import read_soc_temp_c
    from .telemetry_collector import TelemetryCollector
else:
    from agent_telemetry import (
        AgentEventStream,
        ModelPoolConfig,
        SHARED_EVENT_STREAM,
        SHARED_MODEL_CONFIG,
        SHARED_TASK_STORE,
        SHARED_WAKEUP_SCHEDULER,
        WakeupScheduler,
        load_secret,
        save_secret,
    )
    from blackbox_trace import BlackboxTraceLogger
    from body_tools import BODY_TOOL_NAMES, DEFAULT_DSH_WAKE_URL, notify_dsh_wake, send_dsh_wake_sync
    from discovery_beacon import PairingCodeManager
    from kiosk_state import read_soc_temp_c
    from telemetry_collector import TelemetryCollector


LOCAL_MEMORY_URL = os.environ.get("AURA_LOCAL_MEM_URL", "http://127.0.0.1:18082").rstrip("/")


def _http_json(url: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 8.0) -> Dict[str, Any]:
    if payload is None:
        req = urllib.request.Request(url, method="GET")
    else:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


class AgentHubService:
    """Thin board hardware telemetry, pairing, memory sync, and resident-DSH wake forwarder."""

    def __init__(
        self,
        *,
        calendar_sync: Any,
        proposals: Any = None,
        proactive_engine: Any = None,
        state_dict: Dict[str, Any],
        director: Any,
        follow_service: Any,
        servo_owner: Any,
        camera_owner: Any = None,
        hub_capabilities: Any = None,
        execute_action_fn: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        voice_client: Any,
        schedule_coro: Callable[[Any], None],
        broadcast_json: Callable[[Dict[str, Any]], Any],
        broadcast_state: Callable[[], Any],
        model_config: Optional[ModelPoolConfig] = None,
        event_stream: Optional[AgentEventStream] = None,
        wakeup_scheduler: Optional[WakeupScheduler] = None,
        dsh_wake_url: Optional[str] = None,
        system1_health_url: Optional[str] = None,
    ) -> None:
        self.calendar = calendar_sync
        self.proposals = proposals
        self.proactive_engine = proactive_engine
        self.state_dict = state_dict
        self.director = director
        self.follow_service = follow_service
        self.servo_owner = servo_owner
        self.camera_owner = camera_owner
        self.hub_capabilities = hub_capabilities
        self.execute_action_fn = execute_action_fn
        self.voice_client = voice_client
        self.schedule_coro = schedule_coro
        self.broadcast_json = broadcast_json
        self.broadcast_state = broadcast_state
        self.dsh_wake_url = dsh_wake_url or os.environ.get("AURA_DSH_WAKE_URL") or DEFAULT_DSH_WAKE_URL
        self.telemetry = TelemetryCollector(
            dsh_wake_url=self.dsh_wake_url,
            system1_health_url=system1_health_url,
        )
        self._last_dsh_provider: str = ""
        self._last_dsh_model: str = ""

        self.model_config = model_config or SHARED_MODEL_CONFIG
        self.events = event_stream or SHARED_EVENT_STREAM
        self.wakeups = wakeup_scheduler or SHARED_WAKEUP_SCHEDULER
        self.tasks = SHARED_TASK_STORE
        self.pairing_codes = PairingCodeManager(
            calendar_sync,
            on_code_issued=self._on_pairing_code_issued,
            on_paired=self._on_pairing_completed,
        )
        self.director.auto_servo_choreography = bool(self.model_config.get().get("auto_servo_choreography", False))
        self._session_calendar_events: List[Dict[str, Any]] = []
        self._session_calendar_ts: float = 0.0

        self.wakeups.set_on_fire(self._forward_wakeup_to_dsh)

        # Hook ServoController & CameraController traces into unified white-box event stream
        if hasattr(self.servo_owner, "set_trace_callback"):
            self.servo_owner.set_trace_callback(self._on_servo_trace)
        if self.camera_owner is not None:
            if hasattr(self.camera_owner, "set_trace_callback"):
                self.camera_owner.set_trace_callback(self._on_camera_trace)
            saved_cam_policy = str(self.model_config.get().get("camera_control_policy") or "agent_only")
            if hasattr(self.camera_owner, "set_policy"):
                self.camera_owner.set_policy(saved_cam_policy, actor="boot_config", reason="加载已保存摄像头策略")

        # Broadcast every new agent event to live WebSocket listeners (playground + 7-inch kiosk)
        self.events.add_listener(self._on_event_emitted)
        self.wakeups.start()

    def _forward_wakeup_to_dsh(self, job: Any) -> str:
        res = send_dsh_wake_sync(
            "scheduled_wakeup",
            source="wakeup_scheduler",
            payload={
                "wakeup_id": getattr(job, "id", ""),
                "goal": getattr(job, "goal", ""),
                "context": getattr(job, "context", ""),
            },
            wake_url=self.dsh_wake_url,
            timeout_s=2.0,
        )
        if not isinstance(res, dict) or not res.get("ok"):
            err = str((res or {}).get("error") if isinstance(res, dict) else res) or "resident_dsh_wakeup_failed"
            raise RuntimeError(err)
        return str(res.get("trace_id") or "")

    def forward_to_resident_dsh(
        self,
        signal_type: str,
        *,
        source: str,
        payload: Dict[str, Any],
        wait: bool = False,
        timeout_s: Optional[float] = None,
    ) -> Dict[str, Any]:
        resolved_timeout = float(timeout_s) if timeout_s is not None else (55.0 if wait else 2.0)
        res = send_dsh_wake_sync(
            signal_type,
            source=source,
            payload=payload,
            wait=wait,
            wake_url=self.dsh_wake_url,
            timeout_s=resolved_timeout,
        )
        self.events.emit(
            "resident_dsh",
            f"wake_{signal_type}",
            f"已转发信号 {signal_type} 至板端常驻 dsh ({'ok' if res.get('ok') else res.get('error', 'err')})",
            status="ok" if res.get("ok") else "error",
            detail={"signal_type": signal_type, "source": source, "result": res},
        )
        return res

    @staticmethod
    def _extract_reply_from_wake(wake: Dict[str, Any]) -> str:
        direct = str(wake.get("reply") or "").strip()
        if direct:
            return direct
        for call in reversed(list(wake.get("tool_calls") or [])):
            if not isinstance(call, dict):
                continue
            args = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
            if call.get("name") == "screen_surface":
                title = str(args.get("title") or "").strip()
                reason = str(args.get("reason") or args.get("note") or "").strip()
                if title and reason:
                    return f"{title}：{reason}"
                if title or reason:
                    return title or reason
            elif call.get("name") == "sleep_silent":
                reason = str(args.get("reason") or "").strip()
                if reason:
                    return reason
        return ""

    def run_resident_turn(
        self,
        *,
        signal_type: str,
        source: str,
        user_text: str,
        payload: Dict[str, Any],
        wait: bool = True,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        wake = self.forward_to_resident_dsh(
            signal_type,
            source=source,
            payload=payload,
            wait=wait,
            timeout_s=60.0 if wait else 2.0,
        )
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000.0))
        if isinstance(wake, dict):
            w_provider = str(wake.get("provider") or "").strip()
            w_model = str(wake.get("model") or "").strip()
            if w_provider:
                self._last_dsh_provider = w_provider
            if w_model:
                self._last_dsh_model = w_model
        reply_text = self._extract_reply_from_wake(wake) if wait else ""
        turn_ok = bool(wake.get("ok")) and (not wait or bool(wake.get("turn_ok", True)))
        err_text = str(wake.get("turn_error") or wake.get("error") or "").strip()
        if wait and turn_ok and not reply_text:
            turn_ok = False
            err_text = "empty_reply_from_resident_dsh"
        turn = self.events.record_chat_turn({
            "id": str(wake.get("trace_id") or "") or f"turn-{int(time.time() * 1000)}",
            "source": source,
            "user_text": user_text,
            "final_reply": reply_text,
            "ok": turn_ok,
            "error": err_text,
            "model_tier": "resident_dsh",
            "model_name": str(wake.get("model") or wake.get("provider") or "resident_dsh"),
            "total_ms": int(wake.get("total_ms") or elapsed_ms),
            "steps": [],
            "tool_calls": list(wake.get("tool_calls") or []),
        })
        out: Dict[str, Any] = {
            "ok": turn_ok,
            "delegated_to": "resident_dsh",
            "wake": wake,
            "turn": turn,
            "reply": reply_text,
        }
        if err_text:
            out["error"] = err_text
        return out

    def _on_pairing_code_issued(self, code: str, ttl_seconds: int) -> None:
        self.state_dict["status_banner"] = f"安全配对码：{code[:3]} {code[3:]}（{ttl_seconds // 60} 分钟内有效）"
        try:
            self.director.set_state("HAPPY", reason="pairing_code", hold_s=15.0, choreograph=False, line=f"桌面端配对码：{code[:3]} {code[3:]}")
        except Exception:
            pass
        try:
            self.schedule_coro(self.broadcast_state())
        except Exception:
            pass

    def _on_pairing_completed(self) -> None:
        self.state_dict["status_banner"] = "桌面端安全配对已完成"
        try:
            self.director.set_state("HAPPY", reason="pairing_done", hold_s=4.0, choreograph=False, line="安全配对已完成")
        except Exception:
            pass
        try:
            self.schedule_coro(self.broadcast_state())
        except Exception:
            pass

    def _on_event_emitted(self, event: Dict[str, Any]) -> None:
        try:
            self.schedule_coro(self.broadcast_json({"type": "agent_event", "event": event}))
        except Exception:
            pass

    def _on_servo_trace(self, entry: Dict[str, Any]) -> None:
        ok = bool(entry.get("ok"))
        summary = (
            f"[{entry.get('actor')}] {entry.get('from_angle')}° → {entry.get('applied_angle')}° ({entry.get('reason')})"
            if ok
            else f"[{entry.get('actor')}] 舵机被拦截 ({entry.get('error')}) · 请求 {entry.get('requested_angle')}°"
        )
        self.events.emit(
            "servo_controller",
            "servo_move" if ok else "servo_rejected",
            summary,
            status="ok" if ok else "blocked",
            detail=entry,
        )

    def _on_camera_trace(self, entry: Dict[str, Any]) -> None:
        ok = bool(entry.get("ok"))
        action = str(entry.get("action") or "camera")
        labels = {
            "open": "唤醒摄像头",
            "close": "休眠关闭摄像头",
            "capture": "智能体抓拍画面",
            "start_follow": "开启视觉跟随",
            "stop_follow": "停止视觉跟随",
            "policy": "更新摄像头策略",
            "safety_shutdown": "安全/隐私熔断关闭摄像头",
        }
        title = labels.get(action, f"摄像头动作:{action}")
        summary = (
            f"[{entry.get('actor')}] {title} ({entry.get('reason')})"
            if ok
            else f"[{entry.get('actor')}] {title}被拦截 ({entry.get('error')})"
        )
        self.events.emit(
            "camera_controller",
            f"camera_{action}" if ok else "camera_rejected",
            summary,
            status="ok" if ok else "blocked",
            detail=entry,
        )

    @staticmethod
    def _detect_lan_ip() -> str:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))
            return str(s.getsockname()[0])
        except OSError:
            return "127.0.0.1"
        finally:
            s.close()

    def _memory_url(self) -> str:
        return str(self.model_config.get().get("memory_agent", {}).get("service_url") or LOCAL_MEMORY_URL).rstrip("/")

    def search_memories(self, query: str = "", limit: int = 6) -> List[Dict[str, Any]]:
        try:
            from urllib.parse import urlencode

            qs = urlencode({"q": query, "limit": max(1, min(30, int(limit)))})
            data = _http_json(f"{self._memory_url()}/memories?{qs}", timeout=2.5)
            items = data.get("memories")
            return items if isinstance(items, list) else []
        except Exception:
            return []

    def ingest_memory(
        self,
        *,
        content: str,
        title: str = "",
        source_type: str = "screen_ocr",
        thumbnail_b64: str = "",
        mode: str = "local_llm",
        force: bool = True,
    ) -> Dict[str, Any]:
        self.events.emit(
            "memory_agent",
            "memory_ingest_start",
            f"记忆智能体开始消化 [{source_type}]: {(title or content)[:50]}",
            status="running",
            detail={
                "source_type": source_type,
                "title": title[:100],
                "content_preview": content[:160],
                "thumbnail_b64": thumbnail_b64[:120000] if thumbnail_b64 else "",
            },
        )
        try:
            res = _http_json(
                f"{self._memory_url()}/distill",
                {
                    "content": content,
                    "title": title,
                    "source_type": source_type,
                    "mode": mode,
                    "force": force,
                    "persist": True,
                },
                timeout=55.0,
            )
            mem = res.get("memory") or {}
            summary = str(mem.get("anchored_memory") or mem.get("summary") or content[:80])
            self.events.emit(
                "memory_agent",
                "memory_ingest",
                f"已写入统一记忆库: {summary[:90]}",
                status="ok",
                detail={
                    "memory": mem,
                    "deduped": bool(res.get("deduped")),
                    "fallback_reason": res.get("fallback_reason", ""),
                    "thumbnail_b64": thumbnail_b64[:120000] if thumbnail_b64 else "",
                },
            )
            return res
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            self.events.emit(
                "memory_agent",
                "memory_ingest_error",
                f"记忆写入失败: {err[:100]}",
                status="error",
                detail={"error": err, "title": title, "source_type": source_type},
            )
            return {"ok": False, "error": err}

    def consolidate_memories(self, limit: int = 12) -> Dict[str, Any]:
        self.events.emit(
            "memory_agent",
            "memory_consolidate_start",
            f"记忆智能体正在回顾浓缩最近 {limit} 条记忆...",
            status="running",
            detail={"limit": limit},
        )
        try:
            res = _http_json(f"{self._memory_url()}/consolidate", {"limit": limit}, timeout=65.0)
            ok = bool(res.get("ok"))
            mem = res.get("memory") or {}
            self.events.emit(
                "memory_agent",
                "memory_consolidate",
                f"记忆浓缩{'完成' if ok else '跳过'}: {str(mem.get('anchored_memory') or res.get('error') or '')[:90]}",
                status="ok" if ok else "skipped",
                detail=res,
            )
            return res
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            self.events.emit("memory_agent", "memory_consolidate_error", f"记忆浓缩失败: {err[:100]}", status="error", detail={"error": err})
            return {"ok": False, "error": err}

    def sync_memories_from_pc(self, memories: List[Dict[str, Any]]) -> Dict[str, Any]:
        try:
            res = _http_json(f"{self._memory_url()}/sync_from_pc", {"memories": memories}, timeout=8.0)
            added = int(res.get("added") or 0)
            if added > 0:
                self.events.emit(
                    "memory_agent",
                    "memory_sync",
                    f"从 PC 记忆库同步入库 {added} 条正式记忆",
                    detail=res,
                )
                notify_dsh_wake(
                    "pc_memory_sync",
                    source="agent_hub",
                    payload={"added": added},
                    wake_url=self.dsh_wake_url,
                )
            return res
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def _resolve_blackbox_log_path(self, body_tools: Any = None) -> Path:
        logger = getattr(body_tools, "trace_logger", None)
        if logger is not None and getattr(logger, "log_path", None) is not None:
            return Path(logger.log_path)
        cal_dir = getattr(self.calendar, "directory", None)
        if cal_dir is not None:
            return Path(cal_dir) / "blackbox_traces.jsonl"
        return Path(os.environ.get("AURA_BLACKBOX_LOG", "/opt/aura_x5/data/blackbox_traces.jsonl"))

    @staticmethod
    def _read_raw_blackbox_extras(log_path: Path, max_lines: int = 400) -> Dict[str, Dict[str, Any]]:
        """Read latest raw JSONL entries so optional Track-A fields (e.g. system1_signals) are preserved."""
        if not log_path.is_file():
            return {}
        try:
            lines = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()[-max_lines:]
        except OSError:
            return {}
        out: Dict[str, Dict[str, Any]] = {}
        for raw in lines:
            raw = raw.strip()
            if not raw:
                continue
            try:
                item = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            tid = str(item.get("trace_id") or "").strip()
            if tid:
                out[tid] = item
        return out

    @staticmethod
    def _enrich_trace(rec: Dict[str, Any], raw_disk: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        item = dict(rec)
        ctx = item.get("context_snapshot") if isinstance(item.get("context_snapshot"), dict) else {}
        s1 = item.get("system1_signals")
        if not isinstance(s1, dict) and isinstance(raw_disk, dict) and isinstance(raw_disk.get("system1_signals"), dict):
            s1 = dict(raw_disk["system1_signals"])
        if not isinstance(s1, dict) and isinstance(ctx.get("system1_signals"), dict):
            s1 = dict(ctx["system1_signals"])
        if isinstance(s1, dict):
            item["system1_signals"] = s1
        for key in ("source", "signal_type", "trigger_source"):
            if not item.get(key) and isinstance(raw_disk, dict) and raw_disk.get(key):
                item[key] = raw_disk[key]
            elif not item.get(key) and ctx.get(key):
                item[key] = ctx[key]
        return item

    def list_blackbox_traces(self, *, body_tools: Any = None, limit: int = 40) -> List[Dict[str, Any]]:
        cap = max(1, min(200, int(limit)))
        log_path = self._resolve_blackbox_log_path(body_tools)
        raw_by_id = self._read_raw_blackbox_extras(log_path, max_lines=max(400, cap * 4))
        logger = getattr(body_tools, "trace_logger", None)
        if logger is not None and hasattr(logger, "list_traces"):
            base_list = logger.list_traces(limit=cap)
        else:
            base_list = BlackboxTraceLogger(log_path=log_path).list_traces(limit=cap)
        enriched: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for rec in base_list:
            tid = str(rec.get("trace_id") or "")
            if not tid:
                continue
            seen.add(tid)
            enriched.append(self._enrich_trace(rec, raw_by_id.get(tid)))
        # Include any externally appended trace_ids (e.g. System 1 intercepted traces written to JSONL)
        for tid, raw in reversed(list(raw_by_id.items())):
            if tid in seen or len(enriched) >= cap:
                continue
            enriched.append(
                self._enrich_trace(
                    {
                        "trace_id": tid,
                        "timestamp": str(raw.get("timestamp") or ""),
                        "context_snapshot": dict(raw.get("context_snapshot") or {}),
                        "brain_decision": dict(raw["brain_decision"]) if isinstance(raw.get("brain_decision"), dict) else None,
                        "tool_calls": list(raw.get("tool_calls") or []),
                        "user_feedback": dict(raw["user_feedback"]) if isinstance(raw.get("user_feedback"), dict) else None,
                    },
                    raw,
                )
            )
        enriched.sort(key=lambda r: str(r.get("timestamp") or ""), reverse=True)
        return enriched[:cap]

    def get_blackbox_trace(self, trace_id: str, *, body_tools: Any = None) -> Optional[Dict[str, Any]]:
        tid = str(trace_id or "").strip()
        if not tid:
            return None
        log_path = self._resolve_blackbox_log_path(body_tools)
        raw_by_id = self._read_raw_blackbox_extras(log_path)
        logger = getattr(body_tools, "trace_logger", None)
        rec = logger.get_trace(tid) if (logger is not None and hasattr(logger, "get_trace")) else BlackboxTraceLogger(log_path=log_path).get_trace(tid)
        if rec is None:
            raw = raw_by_id.get(tid)
            if raw is None:
                return None
            rec = {
                "trace_id": tid,
                "timestamp": str(raw.get("timestamp") or ""),
                "context_snapshot": dict(raw.get("context_snapshot") or {}),
                "brain_decision": dict(raw["brain_decision"]) if isinstance(raw.get("brain_decision"), dict) else None,
                "tool_calls": list(raw.get("tool_calls") or []),
                "user_feedback": dict(raw["user_feedback"]) if isinstance(raw.get("user_feedback"), dict) else None,
            }
        return self._enrich_trace(rec, raw_by_id.get(tid))

    def safety_belt_snapshot(self, body_tools: Any = None) -> Optional[Dict[str, Any]]:
        belt = getattr(body_tools, "safety_belt", None)
        if belt is not None and hasattr(belt, "budget_snapshot"):
            return dict(belt.budget_snapshot())
        return None

    def resident_dsh_runtime(self, body_tools: Any = None) -> Dict[str, Any]:
        health = self.telemetry.sample_resident_dsh()
        provider = str(health.get("provider") or self._last_dsh_provider or load_secret("AURA_LLM_PROVIDER", "")).strip()
        model = str(health.get("model") or self._last_dsh_model or load_secret("AURA_LLM_MODEL", "")).strip()
        tools = list(health.get("tools") or [])
        if not tools and body_tools is not None and hasattr(body_tools, "list_tools"):
            tools = [str(t.get("name")) for t in body_tools.list_tools() if isinstance(t, dict) and t.get("name")]
        if not tools:
            tools = list(BODY_TOOL_NAMES)
        budget = self.safety_belt_snapshot(body_tools)
        return {
            **health,
            "provider": provider,
            "model": model,
            "tools": tools,
            "safety_belt": budget,
        }

    def screen_runtime_snapshot(self) -> Dict[str, Any]:
        privacy = bool(self.state_dict.get("privacy_shield"))
        has_card = bool(self.state_dict.get("approval_id"))
        buttons = [
            {
                "id": str(b.get("id") or ""),
                "label": str(b.get("label") or ""),
                "intent": str(b.get("intent") or ""),
            }
            for b in (self.state_dict.get("card_buttons") or [])
            if isinstance(b, dict)
        ]
        return {
            "mode": "action_card" if has_card else "standby",
            "status_banner": str(self.state_dict.get("status_banner") or "STANDBY"),
            "action_type": str(self.state_dict.get("action_type") or "standby"),
            "proposal_id": self.state_dict.get("proposal_id"),
            "proposal_title": "" if privacy else str(self.state_dict.get("proposal_title") or ""),
            "proposal_summary": "隐私保护中" if privacy else str(self.state_dict.get("proposal_summary") or ""),
            "active_trace_id": None if privacy else self.state_dict.get("active_trace_id"),
            "card_buttons": [] if privacy else buttons,
            "privacy_shield": privacy,
            "kill_latched": bool(self.state_dict.get("kill_latched")),
            "connected_pc": bool(self.state_dict.get("connected_pc")),
            "window_title": "" if privacy else str(self.state_dict.get("window_title") or ""),
        }

    def live_telemetry_snapshot(self) -> Dict[str, Any]:
        proactive_proposals: List[Dict[str, Any]] = []
        if self.proposals is not None:
            engine = getattr(self.proposals, "engine", None)
            if engine is not None and hasattr(engine, "list_proposals"):
                try:
                    proactive_proposals = list(engine.list_proposals(limit=40))
                except Exception:
                    proactive_proposals = []
        soc_temp = self.state_dict.get("soc_temp_c")
        if soc_temp is None:
            soc_temp = read_soc_temp_c()
        return self.telemetry.snapshot(
            state_dict=self.state_dict,
            follow_status=self.follow_service.status(),
            soc_temp_c=soc_temp,
            proactive_proposals=proactive_proposals,
        )

    def overview(self, *, body_tools: Any = None) -> Dict[str, Any]:
        mem_health: Dict[str, Any] = {}
        try:
            mem_health = _http_json(f"{self._memory_url()}/health", timeout=1.5)
        except Exception as exc:
            mem_health = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        resident_dsh = self.resident_dsh_runtime(body_tools=body_tools)
        system1_gate = self.telemetry.sample_system1_gate()
        safety_belt = resident_dsh.get("safety_belt")
        playground = self.events.active_workers_snapshot()
        for st in playground.get("stations") or []:
            if st.get("id") == "resident_dsh" and float(st.get("last_ts") or 0.0) == 0.0:
                if resident_dsh.get("online"):
                    st["last_summary"] = f"在线 (:{resident_dsh.get('port', 3081)}) · 等待信号唤醒"
                else:
                    st["last_summary"] = f"未连接 (:{resident_dsh.get('port', 3081)})"
            elif st.get("id") == "system1_gate" and float(st.get("last_ts") or 0.0) == 0.0:
                st["last_summary"] = str(system1_gate.get("label") or "未开启（直通中心大脑）")
        return {
            "ok": True,
            "ts": round(time.time(), 3),
            "board_ip": self._detect_lan_ip(),
            "models": self.model_config.get(),
            "resident_dsh": resident_dsh,
            "system1_gate": system1_gate,
            "safety_belt": safety_belt,
            "screen_state": self.screen_runtime_snapshot(),
            "blackbox_traces": self.list_blackbox_traces(body_tools=body_tools, limit=30),
            "playground": playground,
            "events": self.events.recent_events(limit=80),
            "turns": self.events.recent_turns(limit=30),
            "wakeups": self.wakeups.list_jobs(limit=20),
            "tasks": self.tasks.list_tasks(limit=15),
            "servo": {
                "status": self.servo_owner.status(),
                "follow_mode": self.follow_service.mode,
                "auto_choreography": bool(self.director.auto_servo_choreography),
                "trace": self.servo_owner.recent_trace(50) if hasattr(self.servo_owner, "recent_trace") else [],
            },
            "camera": {
                "status": self.camera_owner.status() if self.camera_owner is not None else {
                    "policy": self.model_config.get().get("camera_control_policy", "agent_only"),
                    "owner": "none",
                    "active": False,
                    "streaming": False,
                    "power_state": "standby",
                    "blocked": False,
                    "follow_mode": self.follow_service.mode,
                },
                "policy": self.camera_owner.policy if self.camera_owner is not None else self.model_config.get().get("camera_control_policy", "agent_only"),
                "trace": self.camera_owner.recent_trace(50) if self.camera_owner is not None else [],
            },
            "memory_service": mem_health,
            "recent_memories": self.search_memories(limit=12),
        }


class AgentHubHTTP:
    """HTTP handler mixin plugged into hdmi_server.AuraHTTPHandler."""

    agent_hub: Optional[AgentHubService] = None

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress high-frequency routine 200 OK polling/event access logs that bloat SD-card logs.
        req = str(args[0]) if args else ""
        code = str(args[1]) if len(args) > 1 else ""
        if code == "200" and any(
            p in req for p in ("/api/event ", "/api/status", "/api/agent/overview", "/api/telemetry/live")
        ):
            return
        super().log_message(format, *args)

    def end_headers(self) -> None:
        buf = getattr(self, "_headers_buffer", [])
        lowered = [item.lower() for item in buf]
        path = str(getattr(self, "path", ""))
        if not any(b"cache-control:" in item for item in lowered):
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
            self.send_header("Pragma", "no-cache")
        if not path.startswith("/api/timeline") and not any(b"access-control-allow-origin:" in item for item in lowered):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        super().end_headers()

    def _check_private_client(self) -> bool:
        if hasattr(self, "_require_private_client"):
            return bool(self._require_private_client())
        import ipaddress

        try:
            addr = ipaddress.ip_address(str(self.client_address[0]))
            if addr.is_loopback or addr.is_private:
                return True
        except ValueError:
            pass
        self._send_json({"ok": False, "error": "Local network access required"}, 403)
        return False

    def _agent_hub_get(self) -> bool:
        hub = self.agent_hub
        if hub is None:
            return False
        parsed = urlparse(self.path)
        path = parsed.path
        if not (
            path.startswith("/api/agent/")
            or path in ("/api/telemetry/live", "/api/servo/trace", "/api/camera/trace", "/api/memory/search")
        ):
            return False
        if not self._check_private_client():
            return True

        qs = parse_qs(parsed.query)
        body_tools = getattr(self, "body_tools", None)
        if path == "/api/telemetry/live":
            self._send_json(hub.live_telemetry_snapshot())
            return True
        if path == "/api/memory/search":
            items = hub.search_memories(
                query=(qs.get("q") or [""])[0],
                limit=int((qs.get("limit") or ["20"])[0]),
            )
            self._send_json({"ok": True, "count": len(items), "memories": items})
            return True
        if path == "/api/agent/overview":
            self._send_json(hub.overview(body_tools=body_tools))
            return True
        if path == "/api/agent/traces":
            limit = int((qs.get("limit") or ["40"])[0])
            self._send_json({
                "ok": True,
                "traces": hub.list_blackbox_traces(body_tools=body_tools, limit=limit),
                "screen_state": hub.screen_runtime_snapshot(),
                "safety_belt": hub.safety_belt_snapshot(body_tools),
                "resident_dsh": hub.resident_dsh_runtime(body_tools=body_tools),
                "system1_gate": hub.telemetry.sample_system1_gate(),
            })
            return True
        if path.startswith("/api/agent/traces/"):
            tid = path[len("/api/agent/traces/"):].strip("/")
            rec = hub.get_blackbox_trace(tid, body_tools=body_tools)
            if rec is None:
                self._send_json({"ok": False, "error": "trace_not_found"}, 404)
                return True
            self._send_json({"ok": True, "trace": rec})
            return True
        if path == "/api/agent/events":
            items = hub.events.recent_events(
                limit=int((qs.get("limit") or ["80"])[0]),
                since_seq=int((qs.get("since_seq") or ["0"])[0]),
                agent=(qs.get("agent") or [""])[0],
                kind=(qs.get("kind") or [""])[0],
            )
            self._send_json({"ok": True, "latest_seq": hub.events.latest_seq(), "events": items})
            return True
        if path == "/api/agent/turns":
            limit = int((qs.get("limit") or ["40"])[0])
            self._send_json({"ok": True, "turns": hub.events.recent_turns(limit=limit)})
            return True
        if path == "/api/agent/models":
            self._send_json({"ok": True, "models": hub.model_config.get()})
            return True
        if path == "/api/agent/wakeups":
            self._send_json({"ok": True, "wakeups": hub.wakeups.list_jobs(30)})
            return True
        if path == "/api/agent/tasks":
            limit = int((qs.get("limit") or ["20"])[0])
            self._send_json({"ok": True, "tasks": hub.tasks.list_tasks(limit=limit)})
            return True
        if path == "/api/servo/trace":
            limit = int((qs.get("limit") or ["60"])[0])
            trace = hub.servo_owner.recent_trace(limit) if hasattr(hub.servo_owner, "recent_trace") else []
            self._send_json({
                "ok": True,
                "servo": hub.servo_owner.status(),
                "follow_mode": hub.follow_service.mode,
                "auto_choreography": bool(hub.director.auto_servo_choreography),
                "trace": trace,
            })
            return True
        if path == "/api/camera/trace":
            limit = int((qs.get("limit") or ["60"])[0])
            trace = hub.camera_owner.recent_trace(limit) if hub.camera_owner is not None else []
            self._send_json({
                "ok": True,
                "camera": hub.camera_owner.status() if hub.camera_owner is not None else {},
                "policy": hub.camera_owner.policy if hub.camera_owner is not None else "agent_only",
                "trace": trace,
            })
            return True
        return False

    def _agent_hub_post(self) -> bool:
        hub = self.agent_hub
        if hub is None:
            return False
        parsed = urlparse(self.path)
        path = parsed.path
        handled = {
            "/api/agent/chat",
            "/api/agent/models",
            "/api/agent/config_secret",
            "/api/agent/proactive_pulse",
            "/api/agent/event",
            "/api/agent/wakeups",
            "/api/agent/wakeups/cancel",
            "/api/memory/ingest",
            "/api/memory/consolidate",
            "/api/memory/sync_from_pc",
            "/api/pairing/request",
            "/api/pairing/claim",
        }
        if path not in handled:
            return False
        if not self._check_private_client():
            return True

        try:
            body = self._read_json_body(max_bytes=524288)
        except Exception as exc:
            self._send_json({"ok": False, "error": f"invalid_json: {exc}"}, 400)
            return True

        try:
            if path == "/api/agent/chat":
                text = str(body.get("text") or "").strip()
                if not text:
                    self._send_json({"ok": False, "error": "text is required"}, 400)
                    return True
                extra_meta = body.get("meta") if isinstance(body.get("meta"), dict) else {}
                res = hub.run_resident_turn(
                    signal_type="user_chat",
                    source=str(body.get("source") or "console"),
                    user_text=text,
                    payload={"text": text, "meta": extra_meta},
                    wait=bool(body.get("wait", True)),
                )
                self._send_json(res, 200 if res.get("ok") else 503)
                return True

            if path == "/api/agent/models":
                updated = hub.model_config.update(body)
                if "auto_servo_choreography" in body:
                    hub.director.auto_servo_choreography = bool(updated.get("auto_servo_choreography", False))
                if "camera_control_policy" in body and hub.camera_owner is not None:
                    hub.camera_owner.set_policy(
                        str(updated.get("camera_control_policy") or "agent_only"),
                        actor="console_settings",
                        reason=f"切换摄像头控制权策略为 {updated.get('camera_control_policy')}",
                    )
                hub.events.emit(
                    "resident_dsh",
                    "hardware_policy_updated",
                    f"硬件策略已更新: 舵机自动编排={updated['auto_servo_choreography']}, 摄像头策略={updated.get('camera_control_policy', 'agent_only')}",
                    detail=updated,
                )
                self._send_json({"ok": True, "models": updated})
                return True

            if path == "/api/agent/event":
                ev = hub.events.emit(
                    str(body.get("agent") or "voice_pipeline"),
                    str(body.get("kind") or "log"),
                    str(body.get("summary") or ""),
                    status=str(body.get("status") or "ok"),
                    detail=body.get("detail") if isinstance(body.get("detail"), dict) else {},
                )
                self._send_json({"ok": True, "event": ev})
                return True

            if path == "/api/agent/wakeups":
                job = hub.wakeups.schedule(
                    goal=str(body.get("goal") or ""),
                    after_seconds=body.get("after_seconds"),
                    trigger_at=body.get("trigger_at"),
                    context=str(body.get("context") or ""),
                    created_by=str(body.get("created_by") or "console"),
                    repeat_interval_s=int(body.get("repeat_interval_s") or 0),
                )
                self._send_json({"ok": True, "wakeup": job})
                return True

            if path == "/api/agent/wakeups/cancel":
                ok = hub.wakeups.cancel(str(body.get("id") or ""))
                self._send_json({"ok": ok})
                return True

            if path == "/api/memory/ingest":
                res = hub.ingest_memory(
                    content=str(body.get("content") or ""),
                    title=str(body.get("title") or ""),
                    source_type=str(body.get("source_type") or "screen_ocr"),
                    thumbnail_b64=str(body.get("thumbnail_b64") or ""),
                    mode=str(body.get("mode") or "local_llm"),
                    force=bool(body.get("force", True)),
                )
                self._send_json(res, 200 if res.get("ok") else 500)
                return True

            if path == "/api/agent/config_secret":
                env_name = str(body.get("env_name") or "").strip()
                value = str(body.get("value") or "").strip()
                cfg_now = hub.model_config.get()
                allowed_envs = {
                    str(cfg_now.get("cloud_llm", {}).get("api_key_env") or "AURA_CLOUD_API_KEY"),
                    str(cfg_now.get("vision_llm", {}).get("api_key_env") or "AURA_VISION_API_KEY"),
                }
                if not env_name or not env_name.replace("_", "").isalnum() or env_name != env_name.upper() or env_name not in allowed_envs:
                    self._send_json({"ok": False, "error": f"仅允许配置当前模型池声明的密钥变量：{sorted(allowed_envs)}"}, 400)
                    return True
                saved_to = save_secret(env_name, value)
                hub.events.emit("resident_dsh", "secret_updated", f"已更新密钥环境变量 {env_name}", detail={"env_name": env_name, "saved_to": saved_to})
                self._send_json({"ok": True, "env_name": env_name, "models": hub.model_config.get()})
                return True

            if path == "/api/agent/proactive_pulse":
                reason = str(body.get("reason") or "manual_trigger")
                pulse_payload: Dict[str, Any] = {
                    "context": str(body.get("context") or ""),
                    "force_speak": bool(body.get("force_speak", True)),
                }
                if isinstance(body.get("client_today_events"), list):
                    pulse_payload["client_today_events"] = body["client_today_events"][:12]
                res = hub.run_resident_turn(
                    signal_type="proactive_pulse",
                    source=reason,
                    user_text=f"[主动汇报:{reason}] {pulse_payload['context']}".strip(),
                    payload=pulse_payload,
                    wait=bool(body.get("wait", True)),
                )
                self._send_json(res, 200 if res.get("ok") else 503)
                return True

            if path == "/api/memory/consolidate":
                res = hub.consolidate_memories(limit=int(body.get("limit") or 12))
                self._send_json(res, 200)
                return True

            if path == "/api/memory/sync_from_pc":
                items = body.get("memories")
                if not isinstance(items, list):
                    self._send_json({"ok": False, "error": "memories must be a list"}, 400)
                    return True
                res = hub.sync_memories_from_pc(items)
                self._send_json(res, 200 if res.get("ok") else 500)
                return True

            if path == "/api/pairing/request":
                res = hub.pairing_codes.request_code()
                self._send_json(res, 200)
                return True

            if path == "/api/pairing/claim":
                res = hub.pairing_codes.claim_code(str(body.get("code") or ""))
                self._send_json(res, 200 if res.get("ok") else 400)
                return True
        except ValueError as exc:
            self._send_json({"ok": False, "error": str(exc)}, 400)
            return True
        except Exception as exc:
            self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)
            return True
        return False

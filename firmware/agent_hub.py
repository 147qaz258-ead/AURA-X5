"""AURA-X5 Central Agent Hub & HTTP Mixin for hdmi_server.py.

Keeps hdmi_server.py lean (under guardrail line limits) while exposing:
  - /api/agent/overview      : unified snapshot (models, events, turns, playground stations, wakeups, servo trace)
  - /api/agent/events        : incremental white-box event feed
  - /api/agent/turns         : white-box chat history with prompts, recalled memories & tool calls
  - /api/agent/chat          : run a turn through the single AutonomousOrchestrator
  - /api/agent/models        : inspect/update ModelPoolConfig (local_qwen <-> cloud_llm, servo policy)
  - /api/agent/event         : ingest real events from voice_service / memory_agent / PC daemon
  - /api/agent/wakeups       : inspect/schedule/cancel autonomous wakeups
  - /api/servo/trace         : full ServoController trigger trace
  - /api/memory/ingest       : trigger Memory Agent distillation (with optional real thumbnail)
  - /api/memory/consolidate  : trigger Memory Agent review & consolidation
  - /api/memory/sync_from_pc : push confirmed PC memories into board unified memory store
"""
from __future__ import annotations

import base64
import datetime
import json
import os
import socket
import threading
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qs, urlparse
import urllib.request

if __package__:
    from .agent_telemetry import (
        AgentEventStream,
        AgentTaskStore,
        ModelPoolConfig,
        SHARED_EVENT_STREAM,
        SHARED_MODEL_CONFIG,
        SHARED_TASK_STORE,
        SHARED_WAKEUP_SCHEDULER,
        WakeupScheduler,
        load_secret,
        now_iso,
        save_secret,
    )
    from .autonomous_orchestrator import AutonomousOrchestrator
    from .discovery_beacon import PairingCodeManager
    from .hub_actions import execute_hub_action
else:
    from agent_telemetry import (
        AgentEventStream,
        AgentTaskStore,
        ModelPoolConfig,
        SHARED_EVENT_STREAM,
        SHARED_MODEL_CONFIG,
        SHARED_TASK_STORE,
        SHARED_WAKEUP_SCHEDULER,
        WakeupScheduler,
        load_secret,
        now_iso,
        save_secret,
    )
    from autonomous_orchestrator import AutonomousOrchestrator
    from discovery_beacon import PairingCodeManager
    from hub_actions import execute_hub_action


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
    """Wires AutonomousOrchestrator, Memory Agent, Servo Trace, Wakeups, and Playground state."""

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
        self._last_proactive_ts = time.monotonic()
        self._session_calendar_events: List[Dict[str, Any]] = []
        self._session_calendar_ts: float = 0.0

        self.orchestrator = AutonomousOrchestrator(
            model_config=self.model_config,
            event_stream=self.events,
            wakeup_scheduler=self.wakeups,
            task_store=self.tasks,
            tool_executor=self._execute_tool,
            context_provider=self._gather_context,
            memory_reader=self.search_memories,
            on_proactive_report=self._on_proactive_report,
        )
        self.wakeups.set_on_fire(self._on_wakeup_fire)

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
        self._start_proactive_heartbeat()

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

    def _on_wakeup_fire(self, job: Any) -> str:
        reply = self.orchestrator.handle_wakeup_fire(job)
        if reply and not self.state_dict.get("privacy_shield"):
            self._on_proactive_report(reply, f"wakeup:{getattr(job, 'id', '')}")
        return reply

    def _on_proactive_report(self, reply: str, reason: str = "proactive") -> None:
        clean = str(reply or "").strip()
        if not clean or self.state_dict.get("privacy_shield"):
            return
        try:
            self.director.set_state("HAPPY", reason=f"proactive_{reason[:24]}", hold_s=5.0, choreograph=False, line=clean[:80])
        except Exception:
            pass
        try:
            self.voice_client.post_async("/say", {"text": clean[:140], "emotion": "HAPPY", "source": "proactive"})
        except Exception:
            pass
        try:
            self.schedule_coro(self.broadcast_json({"type": "proactive_report", "reason": reason, "reply": clean}))
        except Exception:
            pass

    def _start_proactive_heartbeat(self) -> None:
        def _loop() -> None:
            while True:
                time.sleep(30.0)
                try:
                    cfg = self.model_config.get()
                    if not cfg.get("proactive_pulse_enabled", True):
                        continue
                    if self.state_dict.get("privacy_shield"):
                        continue
                    interval_s = max(180.0, float(cfg.get("proactive_pulse_interval_min", 15)) * 60.0)
                    if (time.monotonic() - self._last_proactive_ts) < interval_s:
                        continue
                    self._last_proactive_ts = time.monotonic()
                    self.orchestrator.run_proactive_pulse(reason="central_heartbeat", force_speak=False)
                except Exception:
                    pass

        threading.Thread(target=_loop, name="aura-central-proactive", daemon=True).start()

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

    def _calendar_status_safe(self) -> Dict[str, Any]:
        priv = bool(self.state_dict.get("privacy_shield"))
        try:
            return self.calendar.status(private=priv)
        except TypeError:
            st = dict(self.calendar.status())
            if priv:
                st["private"] = True
                st["events"] = []
            return st

    def _gather_context(self, user_text: str) -> Dict[str, Any]:
        # Always recall relevant memories + latest memories so the conversational agent is never amnesiac
        recalled = self.search_memories(query=user_text[:48], limit=4)
        if len(recalled) < 4:
            latest = self.search_memories(query="", limit=4)
            seen = {m.get("id") for m in recalled}
            for item in latest:
                if item.get("id") not in seen:
                    recalled.append(item)
                    seen.add(item.get("id"))

        cal = self._calendar_status_safe()
        today_iso = datetime.date.today().isoformat()
        today_events = [e for e in (cal.get("events") or []) if e.get("date") == today_iso]
        cal_online = bool(cal.get("online"))
        if not today_events and self._session_calendar_events and (time.time() - self._session_calendar_ts) < 600:
            today_events = [e for e in self._session_calendar_events if str(e.get("date") or today_iso) == today_iso]
            cal_online = True

        cam_ctrl = self.camera_owner.status() if self.camera_owner is not None else {}
        return {
            "time": now_iso(),
            "servo_angle": self.servo_owner.angle,
            "servo_owner": self.servo_owner.owner,
            "follow_mode": self.follow_service.mode,
            "camera_state": cam_ctrl.get("power_state", "streaming" if getattr(self.follow_service, "camera", None) and self.follow_service.camera.status().get("streaming") else "standby"),
            "camera_policy": cam_ctrl.get("policy", self.model_config.get().get("camera_control_policy", "agent_only")),
            "camera_owner": cam_ctrl.get("owner", "none"),
            "camera_streaming": bool(cam_ctrl.get("streaming", False)),
            "user_present": self.state_dict.get("user_present"),
            "pc_connected": bool(self.state_dict.get("connected_pc")),
            "pc_window": str(self.state_dict.get("window_title") or ""),
            "today_events": today_events[:8],
            "calendar_online": cal_online,
            "calendar_stale": bool(cal.get("stale")) if cal.get("online") else False,
            "recalled_memories": recalled[:6],
            "scheduled_wakeups": [j for j in self.wakeups.list_jobs(10) if j.get("status") == "scheduled"],
        }

    def _dispatch_hub_action(self, action: Dict[str, Any]) -> Dict[str, Any]:
        if self.hub_capabilities is not None:
            return execute_hub_action(action, registry=self.hub_capabilities, source="orchestrator_tool")
        if self.execute_action_fn is not None:
            return self.execute_action_fn(action)
        return {"ok": False, "error": "no_hub_action_executor"}

    def _execute_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "servo_control":
            if args.get("follow_mode") in ("auto", "idle"):
                return self._dispatch_hub_action({"type": "face_follow", "enabled": args["follow_mode"] == "auto"})
            payload: Dict[str, Any] = {
                "type": "servo",
                "reason": str(args.get("reason") or "orchestrator_decision"),
                "actor": "orchestrator",
                "force": True,
            }
            if args.get("angle") is not None:
                payload["angle"] = float(args["angle"])
            elif args.get("delta_deg") is not None:
                payload["delta_deg"] = float(args["delta_deg"])
            elif args.get("motion"):
                payload["action"] = str(args["motion"])
            else:
                return {"ok": False, "error": "servo_control requires angle, delta_deg, follow_mode, or motion"}
            return self._dispatch_hub_action(payload)

        if name == "memory_search":
            q = str(args.get("query") or "").strip()
            limit = int(args.get("limit") or 5)
            items = self.search_memories(query=q, limit=limit)
            self.events.emit(
                "memory_agent",
                "memory_recall",
                f"记忆检索 '{q[:30]}' 命中 {len(items)} 条",
                detail={"query": q, "count": len(items), "memories": items[:5]},
            )
            return {"ok": True, "query": q, "count": len(items), "memories": items}

        if name == "memory_write":
            content = str(args.get("content") or "").strip()
            title = str(args.get("title") or "智能体记忆").strip()[:80]
            cat = str(args.get("category") or "general").strip()[:32]
            return self.ingest_memory(content=content, title=title, source_type=f"agent_{cat}")

        if name == "memory_consolidate":
            return self.consolidate_memories(limit=int(args.get("limit") or 12))

        if name == "delegate_to_worker":
            goal = str(args.get("goal") or "").strip()
            if not goal:
                return {"ok": False, "error": "empty_goal"}
            # Create an auditable paired proposal / DSH task so PC & 7-inch screen can approve and execute safely
            try:
                if self.proposals is not None and hasattr(self.proposals, "observe_internal"):
                    res = self.proposals.observe_internal(
                        window_title=str(self.state_dict.get("window_title") or "智能体委派任务"),
                        process_name="aura-orchestrator",
                        text_excerpt=goal,
                        source="orchestrator_delegate",
                        force=True,
                        preferred_action="dispatch_dsh",
                    )
                    return {"ok": bool(res.get("ok")), "proposal": res.get("proposal"), "error": res.get("error")}
                if self.proactive_engine is not None:
                    res = self.proactive_engine.observe(
                        window_title=str(self.state_dict.get("window_title") or "智能体委派任务"),
                        process_name="aura-orchestrator",
                        text_excerpt=goal,
                        source="orchestrator_delegate",
                        force=True,
                        preferred_action="dispatch_dsh",
                    )
                    return {"ok": bool(res.get("ok")), "proposal": res.get("proposal"), "error": res.get("error")}
                return {"ok": False, "error": "proposal_engine_unavailable"}
            except Exception as exc:
                return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        if name == "calendar_query":
            cal = self._calendar_status_safe()
            date_iso = str(args.get("date") or datetime.date.today().isoformat()).strip()
            events = [e for e in (cal.get("events") or []) if e.get("date") == date_iso]
            source_mode = "paired_sync"
            cal_online = bool(cal.get("online"))
            if not events and self._session_calendar_events and (time.time() - self._session_calendar_ts) < 600:
                events = [e for e in self._session_calendar_events if str(e.get("date") or date_iso) == date_iso]
                if events:
                    source_mode = "session_context"
                    cal_online = True
            # Include scheduled wakeups for that date as reminder entries
            wakeup_items = [
                {
                    "start_time": str(j.get("trigger_at_iso") or "")[11:16],
                    "title": f"[定时提醒] {j.get('goal') or ''}",
                    "date": str(j.get("trigger_at_iso") or "")[:10],
                }
                for j in self.wakeups.list_jobs(10)
                if j.get("status") == "scheduled" and str(j.get("trigger_at_iso") or "")[:10] == date_iso
            ]
            return {
                "ok": True,
                "date": date_iso,
                "configured": cal.get("configured"),
                "online": cal_online,
                "stale": cal.get("stale"),
                "private": cal.get("private"),
                "source": source_mode,
                "events": events + wakeup_items,
            }

        if name == "camera_look":
            question = str(args.get("question") or "描述你眼前看到了什么").strip()
            keep_open = bool(args.get("keep_open", False))
            save_memory = bool(args.get("save_memory", False))
            reason = str(args.get("reason") or question[:40]).strip()
            cap_meta: Dict[str, Any] = {"woke_temporarily": False, "slept_after": False}
            if self.camera_owner is not None:
                cap = self.camera_owner.capture_frame(
                    actor="orchestrator",
                    reason=reason,
                    auto_wake=True,
                    auto_sleep_after=not keep_open,
                    wait_frame_s=3.8,
                )
                if not cap.get("ok"):
                    return {"ok": False, "error": cap.get("error") or "camera_frame_unavailable"}
                jpeg = cap["jpeg"]
                cap_meta = {
                    "woke_temporarily": bool(cap.get("woke_temporarily")),
                    "slept_after": bool(cap.get("slept_after")),
                    "width": cap.get("width", 0),
                    "height": cap.get("height", 0),
                    "latency_ms": cap.get("latency_ms", 0),
                }
            else:
                jpeg = self.follow_service.camera.get_raw_jpeg() if hasattr(self.follow_service, "camera") else b""
                if not jpeg:
                    return {"ok": False, "error": "camera_frame_unavailable"}

            preview_b64 = base64.b64encode(jpeg).decode("ascii")[:120000]
            vision_res = self._analyze_jpeg_with_vlm(jpeg, question)
            if not vision_res.get("ok"):
                return {**vision_res, **cap_meta}

            answer = str(vision_res.get("description") or "").strip()
            self.events.emit(
                "camera_controller",
                "camera_look",
                f"智能体观察画面: {answer[:85]}",
                status="ok",
                detail={
                    "question": question,
                    "description": answer,
                    "thumbnail_b64": preview_b64,
                    **cap_meta,
                },
            )
            memory_saved = False
            if save_memory and answer:
                mem_res = self.ingest_memory(
                    content=f"摄像头观察（{question}）：{answer}",
                    title=f"视觉观察：{question[:24]}",
                    source_type="camera_vision",
                    thumbnail_b64=preview_b64,
                )
                memory_saved = bool(mem_res.get("ok"))
            return {
                "ok": True,
                "description": answer,
                "thumbnail_b64": preview_b64,
                "memory_saved": memory_saved,
                **cap_meta,
            }

        if name == "camera_control":
            act = str(args.get("action") or "status").strip().lower()
            reason = str(args.get("reason") or f"agent_camera_{act}").strip()
            if act == "scan_scene":
                return self._run_camera_scan_scene(
                    question=str(args.get("question") or "环视周围环境并确认用户是否在桌面附近").strip(),
                    reason=reason,
                )
            payload: Dict[str, Any] = {
                "type": "camera",
                "op": act,
                "actor": "orchestrator",
                "reason": reason,
            }
            if args.get("duration_s") is not None:
                payload["duration_s"] = float(args["duration_s"])
            if act == "stop_follow":
                payload["close_when_idle"] = bool(args.get("close_when_idle", True))
            return self._dispatch_hub_action(payload)

        if name == "switch_screen_room":
            room = str(args.get("room") or "now")
            return self._dispatch_hub_action({"type": "switch_room", "room": room})

        return {"ok": False, "error": f"unknown_tool:{name}"}

    def _analyze_jpeg_with_vlm(self, jpeg: bytes, question: str) -> Dict[str, Any]:
        cfg = self.model_config.get()["vision_llm"]
        base_url = str(cfg.get("base_url") or "").strip()
        model_name = str(cfg.get("model") or "").strip()
        env_name = str(cfg.get("api_key_env") or "AURA_VISION_API_KEY")
        if not base_url or not model_name:
            return {"ok": False, "error": "vision_model_not_configured"}
        api_key = load_secret(env_name)
        if not api_key:
            return {"ok": False, "error": f"vision_api_key_missing:{env_name}"}
        try:
            b64 = base64.b64encode(jpeg).decode("ascii")
            req = urllib.request.Request(
                base_url,
                data=json.dumps({
                    "model": model_name,
                    "messages": [{
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                            {"type": "text", "text": f"用简短口语中文回答：{question}"},
                        ],
                    }],
                    "max_tokens": 160,
                }, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=14.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            answer = str((data.get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()
            return {"ok": True, "description": answer}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def _run_camera_scan_scene(self, *, question: str, reason: str) -> Dict[str, Any]:
        """Coordinate camera + pan servo to scan left/center/right, locate user/objects, and sleep if agent_only."""
        if self.camera_owner is None:
            return {"ok": False, "error": "camera_controller_unavailable"}
        was_active = bool(self.camera_owner.status().get("active"))
        open_res = self.camera_owner.open(actor="orchestrator", reason=f"环视扫描: {reason}", wait_frame_s=3.2)
        if not open_res.get("ok"):
            return open_res

        orig_angle = float(getattr(self.servo_owner, "angle", 90.0))
        scan_angles = (125.0, 90.0, 55.0)
        observations: List[Dict[str, Any]] = []
        best_jpeg = b""
        best_angle = orig_angle
        try:
            for deg in scan_angles:
                self._dispatch_hub_action({
                    "type": "servo",
                    "angle": deg,
                    "reason": f"环视扫描 {int(deg)}°: {reason}",
                    "actor": "orchestrator",
                    "force": True,
                })
                time.sleep(0.55)
                f_st = self.follow_service.status() if hasattr(self.follow_service, "status") else {}
                tracker_st = (f_st.get("tracker") or {}).get("state", "searching")
                jpg = self.follow_service.camera.get_jpeg() or self.follow_service.camera.get_raw_jpeg()
                observations.append({
                    "angle": deg,
                    "tracker_state": tracker_st,
                    "has_frame": bool(jpg),
                })
                if jpg and (tracker_st == "locked" or not best_jpeg):
                    best_jpeg = jpg
                    best_angle = deg
            self._dispatch_hub_action({
                "type": "servo",
                "angle": best_angle if any(o["tracker_state"] == "locked" for o in observations) else orig_angle,
                "reason": "环视扫描结束归位",
                "actor": "orchestrator",
                "force": True,
            })
        finally:
            if not was_active and self.camera_owner.policy == "agent_only" and getattr(self.follow_service, "mode", "idle") != "auto":
                self.camera_owner.close(actor="orchestrator", reason="环视扫描完成自动休眠")

        vision_desc = ""
        preview_b64 = ""
        if best_jpeg:
            preview_b64 = base64.b64encode(best_jpeg).decode("ascii")[:120000]
            vres = self._analyze_jpeg_with_vlm(best_jpeg, question)
            if vres.get("ok"):
                vision_desc = str(vres.get("description") or "")
        self.events.emit(
            "camera_controller",
            "camera_scan_scene",
            f"环视扫描完成（best={int(best_angle)}°）: {(vision_desc or '已完成三向巡视')[:75]}",
            status="ok",
            detail={"angles": observations, "best_angle": best_angle, "description": vision_desc, "thumbnail_b64": preview_b64},
        )
        return {
            "ok": True,
            "angles_scanned": observations,
            "best_angle": best_angle,
            "description": vision_desc,
            "thumbnail_b64": preview_b64,
        }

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
                cfg = self.model_config.get()
                if cfg.get("proactive_pulse_enabled", True) and (time.monotonic() - self._last_proactive_ts) >= 300.0:
                    self._last_proactive_ts = time.monotonic()
                    threading.Thread(
                        target=self.orchestrator.run_proactive_pulse,
                        kwargs={"reason": "pc_memory_sync", "trigger_context": f"刚从电脑同步了 {added} 条最新记忆", "force_speak": False},
                        name="aura-proactive-sync",
                        daemon=True,
                    ).start()
            return res
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def overview(self) -> Dict[str, Any]:
        mem_health: Dict[str, Any] = {}
        try:
            mem_health = _http_json(f"{self._memory_url()}/health", timeout=1.5)
        except Exception as exc:
            mem_health = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return {
            "ok": True,
            "ts": round(time.time(), 3),
            "board_ip": self._detect_lan_ip(),
            "models": self.model_config.get(),
            "playground": self.events.active_workers_snapshot(),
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
        if not (path.startswith("/api/agent/") or path in ("/api/servo/trace", "/api/camera/trace", "/api/memory/search")):
            return False
        if not self._check_private_client():
            return True

        qs = parse_qs(parsed.query)
        if path == "/api/memory/search":
            items = hub.search_memories(
                query=(qs.get("q") or [""])[0],
                limit=int((qs.get("limit") or ["20"])[0]),
            )
            self._send_json({"ok": True, "count": len(items), "memories": items})
            return True
        if path == "/api/agent/overview":
            self._send_json(hub.overview())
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
                extra_meta = body.get("meta") if isinstance(body.get("meta"), dict) else None
                if extra_meta and isinstance(extra_meta.get("client_today_events"), list):
                    hub._session_calendar_events = [
                        {
                            "date": str(item.get("date") or "")[:10],
                            "start_time": str(item.get("start_time") or item.get("start") or "")[:5],
                            "title": str(item.get("title") or "")[:120],
                        }
                        for item in extra_meta["client_today_events"][:15]
                        if isinstance(item, dict) and item.get("title")
                    ]
                    hub._session_calendar_ts = time.time()
                turn = hub.orchestrator.run_turn(
                    text,
                    source=str(body.get("source") or "console"),
                    model_override=body.get("model_tier") or body.get("model_override"),
                    extra_meta=extra_meta,
                )
                self._send_json({"ok": bool(turn.get("ok")), "turn": turn}, 200)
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
                    "orchestrator",
                    "model_config_updated",
                    f"模型配置已更新: 主对话={updated['primary_chat_model']}, 舵机自动编排={updated['auto_servo_choreography']}, 摄像头策略={updated.get('camera_control_policy', 'agent_only')}",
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
                hub.events.emit("orchestrator", "secret_updated", f"已更新密钥环境变量 {env_name}", detail={"env_name": env_name, "saved_to": saved_to})
                self._send_json({"ok": True, "env_name": env_name, "models": hub.model_config.get()})
                return True

            if path == "/api/agent/proactive_pulse":
                if isinstance(body.get("client_today_events"), list):
                    hub._session_calendar_events = [
                        {
                            "date": str(item.get("date") or "")[:10],
                            "start_time": str(item.get("start_time") or item.get("start") or "")[:5],
                            "title": str(item.get("title") or "")[:120],
                        }
                        for item in body["client_today_events"][:15]
                        if isinstance(item, dict) and item.get("title")
                    ]
                    hub._session_calendar_ts = time.time()
                res = hub.orchestrator.run_proactive_pulse(
                    reason=str(body.get("reason") or "manual_trigger"),
                    trigger_context=str(body.get("context") or ""),
                    force_speak=bool(body.get("force_speak", True)),
                )
                hub._last_proactive_ts = time.monotonic()
                self._send_json(res, 200)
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

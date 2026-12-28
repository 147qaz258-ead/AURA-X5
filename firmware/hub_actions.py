"""Unified device & voice action routing backed by BoardCapabilityRegistry."""
from __future__ import annotations

import json
import os
from typing import Any, Callable
import urllib.request

if __package__:
    from .capability_registry import BoardCapabilityRegistry, CapabilityDescriptor
    from .kiosk_state import append_memory
else:
    from capability_registry import BoardCapabilityRegistry, CapabilityDescriptor
    from kiosk_state import append_memory

LOCAL_MEMORY_URL = os.environ.get("AURA_LOCAL_MEM_URL", "http://127.0.0.1:18082").rstrip("/")

VOICE_ROUTE_MAP = {
    "say": "/say",
    "ask": "/ask",
    "stop": "/stop",
    "mute": "/mute",
    "volume": "/volume",
    "wake": "/wake",
    "sfx": "/sfx",
    "profile": "/profile",
}

ACTION_KIND_TO_CAPABILITY = {
    "switch_room": "cap.board.ui_room",
    "ui_nav_step": "cap.board.ui_nav",
    "add_memory": "cap.board.memory_append",
    "volume_delta": "cap.board.audio_volume_delta",
    "volume_set": "cap.board.audio_volume_set",
    "servo": "cap.board.servo",
    "camera": "cap.board.camera",
    "face_follow": "cap.board.face_follow",
    "open_desktop": "cap.board.open_desktop",
    "set_character_state": "cap.board.character_state",
    "dispatch_task": "cap.board.dispatch_task",
}


def apply_turntable_action(
    cmd: str,
    *,
    director: Any,
    follow_service: Any,
    servo_owner: Any,
    sync_turntable: Callable[[], None],
) -> None:
    norm = str(cmd or "center").strip().lower()
    if norm.startswith("turntable_"):
        norm = norm[len("turntable_"):]
    if norm in ("privacy", "sleep", "shy"):
        if follow_service.mode == "auto":
            follow_service.set_mode("idle")
        director.perform_servo_emote(norm, force=True)
    elif norm in (
        "dance", "happy", "nod", "curious", "think", "scan", "greet", "wave",
        "stretch", "neck_care", "peek", "breathe", "shake", "no", "celebrate",
        "glance_left", "glance_right", "left", "right", "center",
    ):
        director.perform_servo_emote(norm, force=True)
    else:
        if hasattr(servo_owner, "glide_to"):
            servo_owner.center(source="agent", smooth=True)
        else:
            servo_owner.center(source="agent")
    sync_turntable()


def apply_voice_response(action: str, res: dict[str, Any] | None, director: Any) -> None:
    if not res:
        return
    if action == "volume" and "value" in res:
        director.handle_event({"topic": "voice.volume", "value": res["value"]})
    elif action == "mute" and "muted" in res:
        director.handle_event({"topic": "voice.mute", "muted": res["muted"]})
    elif action == "profile" and "profile" in res:
        director.handle_event({"topic": "voice.profile", "profile": res["profile"]})
    elif action == "wake":
        director.set_state("LISTENING", reason="voice_wake", hold_s=10.0, line="请讲，我在听～")
    elif action == "stop":
        director.set_state("IDLE", reason="voice_stop")


def dispatch_voice_http(
    payload: dict[str, Any],
    *,
    voice_client: Any,
    director: Any,
    sync_character: Callable[[], None],
    schedule_broadcast: Callable[[], None],
) -> tuple[int, dict[str, Any]]:
    action = str(payload.get("action") or "")
    endpoint = VOICE_ROUTE_MAP.get(action)
    if not endpoint:
        return 400, {"ok": False, "error": f"unknown voice action: {action}"}
    res = voice_client.post_sync(endpoint, payload)
    if res is None:
        return 503, {"ok": False, "error": "voice_service_unreachable"}
    apply_voice_response(action, res, director)
    sync_character()
    schedule_broadcast()
    return 200, {"ok": True, "result": res}


def create_hub_capability_registry(
    *,
    get_core: Callable[[], Any],
    state_dict: dict[str, Any],
    director: Any,
    follow_service: Any,
    servo_owner: Any,
    voice_client: Any,
    camera_owner: Any = None,
    schedule_coro: Callable[[Any], None],
    broadcast_json: Callable[[dict[str, Any]], Any],
    broadcast_state: Callable[[], Any],
    sync_character: Callable[[dict[str, Any] | None], None],
    sync_turntable: Callable[[], None],
    offer_voice_task: Callable[[str], Any],
    clear_voice_temp_follow: Callable[[], None],
) -> BoardCapabilityRegistry:
    registry = BoardCapabilityRegistry(
        kill_check=lambda: bool(get_core().kill_latched),
        privacy_check=lambda: bool(state_dict.get("privacy_shield")),
    )

    def _switch_room(action: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
        room = str(action.get("room") or "now")
        schedule_coro(broadcast_json({"type": "ui_navigate", "room": room}))
        return {"ok": True, "room": room}

    def _ui_nav_step(action: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
        delta = int(action.get("delta", 1))
        schedule_coro(broadcast_json({"type": "ui_navigate", "delta": delta}))
        return {"ok": True, "delta": delta}

    def _add_memory(action: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
        text = str(action.get("text") or "").strip()
        agent = str(action.get("agent") or "语音记忆")
        title = str(action.get("title") or agent).strip()[:80]
        source_type = str(action.get("source_type") or "voice_note").strip()[:32]
        if not text:
            return {"ok": False, "error": "empty_memory_text"}

        persisted_id = ""
        persist_error = ""
        try:
            body = json.dumps(
                {
                    "title": title,
                    "content": text,
                    "source_type": source_type,
                    "mode": "local_llm",
                    "force": True,
                    "persist": True,
                },
                ensure_ascii=False,
            ).encode("utf-8")
            req = urllib.request.Request(
                f"{LOCAL_MEMORY_URL}/distill",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            if isinstance(data, dict) and data.get("ok"):
                persisted_id = str((data.get("memory") or {}).get("id") or "")
        except Exception as exc:
            persist_error = f"{type(exc).__name__}: {exc}"

        append_memory(state_dict, agent, text, scene="voice")
        stats = dict(state_dict.get("memory_stats") or {"total": 0, "today": 0, "scenes": {}})
        stats["total"] = int(stats.get("total", 0)) + 1
        stats["today"] = int(stats.get("today", 0)) + 1
        state_dict["memory_stats"] = stats
        schedule_coro(broadcast_state())
        return {
            "ok": bool(persisted_id) or not persist_error,
            "text": text,
            "persisted": bool(persisted_id),
            "memory_id": persisted_id,
            "persist_error": persist_error,
        }

    def _volume_delta(action: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
        res = voice_client.post_sync("/volume", {"delta": int(action.get("delta", 0))})
        return {"ok": bool(res), "result": res}

    def _volume_set(action: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
        res = voice_client.post_sync(
            "/volume",
            {"value": int(action.get("value", 152)), "persist": bool(action.get("persist", False))},
        )
        return {"ok": bool(res), "result": res}

    def _servo(action: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
        reason = str(action.get("reason") or action.get("action") or "agent_servo_tool")
        actor = str(action.get("actor") or "orchestrator")
        force = bool(action.get("force", True))
        # Direct numeric angle or relative delta (autonomous model decision)
        if action.get("angle") is not None:
            if follow_service.mode == "auto":
                servo_owner.preempt_auto(4.0)
            if hasattr(servo_owner, "glide_to"):
                res = servo_owner.glide_to(
                    float(action["angle"]),
                    source="agent",
                    force=force,
                    reason=reason,
                    actor=actor,
                )
            else:
                res = servo_owner.set_angle(
                    float(action["angle"]),
                    source="agent",
                    force=force,
                    reason=reason,
                    actor=actor,
                )
            sync_turntable()
            schedule_coro(broadcast_state())
            return res
        if action.get("delta_deg") is not None:
            if follow_service.mode == "auto":
                servo_owner.preempt_auto(4.0)
            if hasattr(servo_owner, "glide_to"):
                res = servo_owner.move_relative(
                    float(action["delta_deg"]),
                    source="agent",
                    force=force,
                    reason=reason,
                    actor=actor,
                    smooth=True,
                )
            else:
                res = servo_owner.move_relative(
                    float(action["delta_deg"]),
                    source="agent",
                    force=force,
                    reason=reason,
                    actor=actor,
                )
            sync_turntable()
            schedule_coro(broadcast_state())
            return res
        apply_turntable_action(
            str(action.get("action") or "center"),
            director=director,
            follow_service=follow_service,
            servo_owner=servo_owner,
            sync_turntable=sync_turntable,
        )
        schedule_coro(broadcast_state())
        return {"ok": True, "angle": servo_owner.angle, "reason": reason}

    def _camera(action: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
        op = str(action.get("op") or action.get("action") or "status").strip().lower()
        actor = str(action.get("actor") or "orchestrator")
        reason = str(action.get("reason") or f"camera_{op}")
        if camera_owner is None:
            return {"ok": False, "error": "camera_controller_unavailable"}

        if op in ("open", "wake", "start"):
            res = camera_owner.open(
                actor=actor,
                reason=reason,
                owner=str(action.get("owner") or "agent"),
                duration_s=action.get("duration_s"),
                wait_frame_s=float(action.get("wait_frame_s") or 2.5),
            )
        elif op in ("close", "sleep", "stop"):
            res = camera_owner.close(actor=actor, reason=reason)
        elif op == "start_follow":
            res = camera_owner.set_follow(True, actor=actor, reason=reason)
            sync_turntable()
        elif op == "stop_follow":
            res = camera_owner.set_follow(
                False,
                actor=actor,
                reason=reason,
                close_when_idle=bool(action.get("close_when_idle", False)),
            )
            sync_turntable()
        elif op == "policy":
            res = camera_owner.set_policy(str(action.get("policy") or "agent_only"), actor=actor, reason=reason)
        elif op == "auto_orient":
            if not camera_owner.is_streaming():
                open_res = camera_owner.open(actor=actor, reason=f"自动摆正前唤醒: {reason}", wait_frame_s=3.0)
                if not open_res.get("ok"):
                    return open_res
            res = follow_service.auto_orient(include_tilt=bool(action.get("include_tilt", True)))
        elif op == "set_orientation":
            res = follow_service.set_orientation(
                rotate=action.get("rotate"),
                tilt_deg=action.get("tilt_deg"),
                flip_h=action.get("flip_h"),
                zoom=action.get("zoom"),
                expand_tilt=action.get("expand_tilt"),
            )
        elif op == "status":
            res = {"ok": True, "status": camera_owner.status(), "camera": follow_service.camera.status()}
        else:
            return {"ok": False, "error": f"unsupported_camera_op:{op}"}

        state_dict["face_follow"] = follow_service.status()
        state_dict["camera_control"] = camera_owner.status()
        schedule_coro(broadcast_state())
        return res

    def _face_follow(action: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
        enabled = bool(action.get("enabled", True))
        clear_voice_temp_follow()
        if camera_owner is not None:
            reply = camera_owner.set_follow(
                enabled,
                actor=str(action.get("actor") or "orchestrator"),
                reason=str(action.get("reason") or ("开启人脸跟随" if enabled else "关闭人脸跟随")),
                close_when_idle=bool(action.get("close_when_idle", False)),
            )
            state_dict["camera_control"] = camera_owner.status()
        else:
            reply = follow_service.set_mode("auto" if enabled else "idle")
        sync_turntable()
        state_dict["face_follow"] = follow_service.status()
        schedule_coro(broadcast_state())
        return reply

    def _open_desktop(_action: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
        if director.state == "SLEEPING":
            director.set_state("IDLE", reason="open_desktop")
        schedule_coro(broadcast_json({"type": "ui_navigate", "room": "memory"}))
        sync_character(None)
        schedule_coro(broadcast_state())
        return {"ok": True, "room": "memory"}

    def _character_state(action: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
        st = str(action.get("state") or "IDLE").upper()
        snap = director.set_state(
            st,
            reason=str(action.get("reason", "api")),
            hold_s=action.get("hold_s"),
            line=str(action.get("line", "")),
        )
        return {"ok": True, "character": snap}

    def _dispatch_task(action: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
        prompt = str(action.get("prompt") or "").strip()
        if not prompt:
            return {"ok": False, "error": "task_unavailable"}
        schedule_coro(offer_voice_task(prompt))
        return {"ok": True, "status": "pending_approval"}

    for desc in (
        CapabilityDescriptor("cap.board.ui_room", "切换触屏房间", "hardware", "read", "切换 7 寸触屏界面房间", _switch_room, blocked_by_kill=False),
        CapabilityDescriptor("cap.board.ui_nav", "步进切换界面", "hardware", "read", "步进切换触屏视图", _ui_nav_step, blocked_by_kill=False),
        CapabilityDescriptor("cap.board.memory_append", "追加语音记忆", "knowledge", "write_local", "将语音要点追加至板端记忆流", _add_memory, blocked_in_privacy=True),
        CapabilityDescriptor("cap.board.audio_volume_delta", "相对调节音量", "hardware", "hardware_control", "按步长调节板端扬声器音量", _volume_delta, blocked_by_kill=False),
        CapabilityDescriptor("cap.board.audio_volume_set", "设置绝对音量", "hardware", "hardware_control", "设置板端扬声器音量", _volume_set, blocked_by_kill=False),
        CapabilityDescriptor("cap.board.servo", "控制旋转底座", "hardware", "hardware_control", "驱动 MG996R 舵机底座执行安全动作", _servo),
        CapabilityDescriptor("cap.board.camera", "智能体控制摄像头", "hardware", "hardware_control", "由智能体按需唤醒、关闭、视觉跟随、摆正或管理摄像头策略", _camera, blocked_in_privacy=True),
        CapabilityDescriptor("cap.board.face_follow", "开关人脸跟随", "hardware", "hardware_control", "开启或关闭端侧人脸视觉伺服", _face_follow, blocked_in_privacy=True),
        CapabilityDescriptor("cap.board.open_desktop", "打开记忆视图", "hardware", "read", "唤醒桌宠并跳转到记忆面板", _open_desktop, blocked_by_kill=False),
        CapabilityDescriptor("cap.board.character_state", "设置角色状态", "hardware", "write_local", "切换板端角色状态机情绪与台词", _character_state, blocked_by_kill=False),
        CapabilityDescriptor("cap.board.dispatch_task", "发起语音 DSH 提案", "cloud", "external", "将语音指令封装为待触屏确认的 DSH 提案", _dispatch_task, blocked_in_privacy=True),
    ):
        registry.register(desc)

    return registry


def execute_hub_action(
    action: dict[str, Any],
    *,
    registry: BoardCapabilityRegistry,
    source: str = "hub_action",
) -> dict[str, Any]:
    """Execute unified actions through BoardCapabilityRegistry."""
    kind = str(action.get("type") or "")
    if kind == "proposal_decision":
        return {"ok": False, "error": "local_touch_required"}
    cap_id = ACTION_KIND_TO_CAPABILITY.get(kind)
    if not cap_id:
        return {"ok": False, "error": f"unsupported_action:{kind}"}
    return registry.invoke(cap_id, action, source=source)

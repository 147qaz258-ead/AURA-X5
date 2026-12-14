"""Unified device & voice action routing backed by BoardCapabilityRegistry."""
from __future__ import annotations

from typing import Any, Callable

if __package__:
    from .capability_registry import BoardCapabilityRegistry, CapabilityDescriptor
    from .kiosk_state import append_memory
else:
    from capability_registry import BoardCapabilityRegistry, CapabilityDescriptor
    from kiosk_state import append_memory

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
    elif norm in ("dance", "happy", "nod", "curious", "think", "scan", "greet", "left", "right", "center"):
        director.perform_servo_emote(norm)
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
        if text:
            append_memory(state_dict, agent, text, scene="voice")
            stats = dict(state_dict.get("memory_stats") or {"total": 0, "today": 0, "scenes": {}})
            stats["total"] = int(stats.get("total", 0)) + 1
            stats["today"] = int(stats.get("today", 0)) + 1
            state_dict["memory_stats"] = stats
            schedule_coro(broadcast_state())
        return {"ok": True, "text": text}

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
        apply_turntable_action(
            str(action.get("action") or "center"),
            director=director,
            follow_service=follow_service,
            servo_owner=servo_owner,
            sync_turntable=sync_turntable,
        )
        schedule_coro(broadcast_state())
        return {"ok": True, "angle": servo_owner.angle}

    def _face_follow(action: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
        enabled = bool(action.get("enabled", True))
        clear_voice_temp_follow()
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

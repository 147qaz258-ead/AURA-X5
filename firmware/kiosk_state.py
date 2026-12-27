"""Kiosk UI state helpers and unified single-card touchscreen approval bridge."""
from __future__ import annotations

import ipaddress
from pathlib import Path
import secrets
import time
from typing import Any

PC_OFFLINE_AFTER_S = 18.0
PROPOSAL_SNOOZE_TTL_S = 25.0
PROPOSAL_PENDING_EXEC_TTL_S = 20.0
PROPOSAL_BLOCKED_TTL_S = 5.0


def read_soc_temp_c() -> float | None:
    thermal_root = Path("/sys/class/thermal")
    if not thermal_root.exists():
        return None
    temps = []
    for zone in sorted(thermal_root.glob("thermal_zone*/temp")):
        try:
            v = int(zone.read_text(encoding="utf-8").strip())
            if 0 < v < 150000:
                temps.append(v / 1000.0)
        except (OSError, ValueError):
            continue
    return round(max(temps), 1) if temps else None


def build_initial_state(
    *,
    active_model_path: str | None,
    ocr_ready: bool,
    servo_owner: Any,
    telemetry_dict: dict[str, Any],
    director_snap: dict[str, Any],
) -> dict[str, Any]:
    return {
        "type": "ui_state",
        "connected_pc": False,
        "approval_id": None,
        "proposal_id": None,
        "proposal_source": None,
        "active_trace_id": None,
        "card_buttons": [],
        "proposal_title": "早安~ 我已经准备好陪你工作啦",
        "proposal_summary": "我会默默记住你今天在忙的事情，顺手帮你整理报错、保存进度、汇总页面要点，并联动 DSH 替你分担后台任务。",
        "action_type": "standby",
        "action_label": "好的，就这么办",
        "proposal_expires_at": 0.0,
        "proposal_expire_reason": "",
        "scene": "idle",
        "memory_note": "",
        "pet_mood": "idle",
        "dispatch_to_dsh": False,
        "provider": "standby",
        "window_title": "",
        "diff_pct": 0.0,
        "evidence_frame_id": "idle",
        "status_banner": "STANDBY",
        "kill_latched": False,
        "privacy_shield": False,
        "bpu_model": active_model_path or "NONE",
        "bpu_ms": None,
        "bpu_fps": None,
        "soc_temp_c": None,
        "privacy_mic_on": None,
        "user_present": None,
        "preview_b64": None,
        "history": [],
        "memory_journal": [
            {"time": time.strftime("%H:%M"), "agent": "记忆管家", "scene": "idle", "text": "桌面陪伴已上线，开始记录今日工作流"}
        ],
        "memory_stats": {"total": 1, "today": 1, "scenes": {}},
        "taskboard": [],
        "active_skit": "idle",
        "skit_nonce": 0,
        "edge_ai": {
            "pose_status": "standby",
            "posture_alert": False,
            "voice_emotion": "neutral",
            "local_llm_ready": False,
            "offline_ocr_ready": ocr_ready,
            "last_ocr_ms": None,
            "last_ocr_preview": "",
        },
        "turntable_connected": servo_owner.available,
        "turntable_status": servo_owner.status(),
        "turntable_angle": servo_owner.angle,
        "telemetry": telemetry_dict,
        "character": director_snap,
        "voice": director_snap["voice"],
        "gesture": director_snap["gesture"],
    }


def append_history(state_dict: dict[str, Any], title: str, status: str) -> None:
    stamp = time.strftime("%H:%M:%S")
    hist = list(state_dict.get("history", []))
    hist.insert(0, f"[{stamp}] {status}: {title[:36]}")
    state_dict["history"] = hist[:6]


def append_memory(state_dict: dict[str, Any], agent: str, text: str, scene: str = "general") -> None:
    stamp = time.strftime("%H:%M")
    journal = list(state_dict.get("memory_journal", []))
    if journal and journal[0].get("text") == text:
        return
    journal.insert(0, {"time": stamp, "agent": agent, "scene": scene, "text": text[:72]})
    state_dict["memory_journal"] = journal[:15]


def has_pending_proposal(core: Any, state_dict: dict[str, Any]) -> bool:
    return bool(state_dict.get("approval_id") and not core.kill_latched and not state_dict.get("privacy_shield"))


def is_local_kiosk_ws(websocket: Any) -> bool:
    # Only the on-device WebView may confirm a card. Other clients can display status.
    if not websocket.remote_address or websocket.remote_address[0] != "127.0.0.1":
        return False
    request = getattr(websocket, "request", None)
    headers = request.headers if request is not None else getattr(websocket, "request_headers", {})
    return headers.get("Origin") in {
        f"http://{name}:{port}" for name in ("127.0.0.1", "localhost") for port in (18080, 18081, 8080)
    }


def is_private_client_ip(addr: str) -> bool:
    try:
        client_ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return bool(client_ip.is_private or client_ip.is_loopback)


def is_same_origin_local_request(addr: str, host: str, origin: str, fetch_site: str) -> bool:
    if not is_private_client_ip(addr) or not host:
        return False
    if origin and origin != f"http://{host}":
        return False
    if fetch_site not in ("", "same-origin", "none"):
        return False
    return True


def sanitize_state_for_client(state_dict: dict[str, Any], *, is_local_kiosk: bool) -> dict[str, Any]:
    """Strip internal fields plus sensitive desktop previews, memory text, and approval tokens."""
    view = {k: v for k, v in state_dict.items() if not str(k).startswith("_")}
    privacy = bool(view.get("privacy_shield"))
    if privacy:
        view["preview_b64"] = None
        view["approval_id"] = None
        view["active_trace_id"] = None
        view["card_buttons"] = []
        view["window_title"] = "隐私保护中"
    if not is_local_kiosk:
        view["approval_id"] = None
        view["active_trace_id"] = None
        view["card_buttons"] = []
        view["preview_b64"] = None
        view["memory_journal"] = []
        view["window_title"] = ""
        if view.get("proposal_source") == "paired_proposal" or privacy:
            view["proposal_summary"] = "请在设备本机触屏查看详情"
    return view


def mark_pc_seen(state_dict: dict[str, Any], *, now: float | None = None) -> bool:
    """Record authenticated PC activity and flip connected_pc=True. Returns True if state changed."""
    now_m = time.monotonic() if now is None else float(now)
    prev = bool(state_dict.get("connected_pc"))
    state_dict["_pc_last_seen_mono"] = now_m
    state_dict["connected_pc"] = True
    return not prev


def refresh_connected_pc(
    state_dict: dict[str, Any],
    *,
    calendar: Any = None,
    now: float | None = None,
    offline_after_s: float = PC_OFFLINE_AFTER_S,
) -> bool:
    """Derive connected_pc from recent authenticated calendar/RPC/bridge activity.

    Clears stale desktop preview and window title when transitioning online -> offline.
    Returns True if connected_pc changed.
    """
    now_m = time.monotonic() if now is None else float(now)
    cal_online = False
    if calendar is not None:
        cal_lock = getattr(calendar, "lock", None)
        if cal_lock is not None:
            with cal_lock:
                cal_last = getattr(calendar, "last_seen", None)
        else:
            cal_last = getattr(calendar, "last_seen", None)
        cal_online = isinstance(cal_last, (int, float)) and (now_m - float(cal_last)) < offline_after_s

    last_seen = state_dict.get("_pc_last_seen_mono")
    bridge_online = isinstance(last_seen, (int, float)) and (now_m - float(last_seen)) < offline_after_s
    derived = bool(cal_online or bridge_online)
    prev = bool(state_dict.get("connected_pc"))
    state_dict["connected_pc"] = derived
    if not derived:
        if prev or state_dict.get("preview_b64") is not None:
            state_dict["preview_b64"] = None
        if prev:
            state_dict["window_title"] = ""
    return derived != prev


def reset_kiosk_to_standby(
    core: Any,
    state_dict: dict[str, Any],
    *,
    status_banner: str | None = None,
    clear_core: bool = True,
) -> None:
    """Deterministically reset kiosk proposal card state back to quiet standby."""
    if clear_core and core is not None and core.current_proposal() is not None:
        core.reject_current()
    privacy = bool(state_dict.get("privacy_shield"))
    kill_latched = bool(getattr(core, "kill_latched", False)) or bool(state_dict.get("kill_latched"))
    if status_banner is None:
        if kill_latched:
            resolved_banner = "KILL SWITCH"
        elif privacy:
            resolved_banner = "PRIVACY SHIELD"
        else:
            resolved_banner = "STANDBY"
    else:
        resolved_banner = status_banner
    state_dict.update(
        approval_id=None,
        proposal_id=None,
        proposal_source=None,
        active_trace_id=None,
        card_buttons=[],
        proposal_title="",
        proposal_summary="",
        action_type="standby",
        action_label="好的，就这么办",
        provider="standby",
        evidence_frame_id="idle",
        voice_task=False,
        proposal_expires_at=0.0,
        proposal_expire_reason="",
        status_banner=resolved_banner,
    )
    if not privacy:
        state_dict["pet_mood"] = "idle"


def set_card_expiry(
    state_dict: dict[str, Any],
    ttl_s: float,
    *,
    reason: str = "done",
    now: float | None = None,
) -> None:
    base = time.time() if now is None else float(now)
    state_dict["proposal_expires_at"] = round(base + max(0.5, float(ttl_s)), 2)
    state_dict["proposal_expire_reason"] = reason


def expire_kiosk_card(
    core: Any,
    state_dict: dict[str, Any],
    *,
    now: float | None = None,
    on_feedback: Any = None,
) -> bool:
    """Auto-reset an expired pending/approved/blocked card back to quiet standby."""
    expires_at = float(state_dict.get("proposal_expires_at") or 0.0)
    if expires_at <= 0.0:
        return False
    if state_dict.get("action_type") in (None, "", "standby") and not state_dict.get("approval_id"):
        state_dict["proposal_expires_at"] = 0.0
        state_dict["proposal_expire_reason"] = ""
        return False
    current_ts = time.time() if now is None else float(now)
    if current_ts < expires_at:
        return False
    reason = str(state_dict.get("proposal_expire_reason") or "done")
    title = str(state_dict.get("proposal_title") or state_dict.get("proposal_id") or "提案")
    expired_pid = state_dict.get("proposal_id")
    expired_tid = state_dict.get("active_trace_id")
    if reason == "snooze":
        append_history(state_dict, title, "SNOOZED")
        if on_feedback is not None and (expired_tid or expired_pid):
            on_feedback(
                decision="snooze",
                proposal_id=expired_pid,
                trace_id=expired_tid,
                actor="kiosk_timeout",
                button_id=None,
            )
    reset_kiosk_to_standby(core, state_dict)
    return True


def display_proposal(
    core: Any,
    state_dict: dict[str, Any],
    prop: Any,
    *,
    voice_task: bool = False,
    proposal_source: str = "ws_card",
    snooze_ttl_s: float = PROPOSAL_SNOOZE_TTL_S,
    trace_id: str | None = None,
    card_buttons: list[dict[str, str]] | None = None,
) -> None:
    core.replace_displayed(prop)
    state_dict["voice_task"] = voice_task
    state_dict["proposal_source"] = proposal_source
    state_dict["active_trace_id"] = trace_id
    state_dict["card_buttons"] = list(card_buttons or [])
    state_dict.update(
        proposal_id=prop.proposal_id,
        approval_id=secrets.token_hex(16),
        proposal_title=prop.title,
        proposal_summary=prop.summary,
        status_banner="PENDING APPROVAL",
    )
    set_card_expiry(state_dict, snooze_ttl_s, reason="snooze")


def _resolve_button_id(
    decision: str,
    explicit_button_id: str | None,
    card_buttons: list[dict[str, Any]],
) -> str | None:
    if explicit_button_id:
        return str(explicit_button_id)
    intent_map = {"approve": "accept", "snooze": "snooze", "reject": "dismiss"}
    target_intent = intent_map.get(decision)
    for btn in card_buttons:
        if isinstance(btn, dict) and btn.get("intent") == target_intent and btn.get("id"):
            return str(btn["id"])
    return None


def decide_displayed(
    core: Any,
    state_dict: dict[str, Any],
    decision: str,
    approval_id: str | None,
    *,
    paired_proposals: Any = None,
    approved_by: str = "touch_7inch",
    on_feedback: Any = None,
    button_id: str | None = None,
) -> dict[str, Any] | None:
    """Consume the visible offer before any I/O. Never turn a blocked decision into approval."""
    current = core.current_proposal()
    if (
        decision not in ("approve", "reject", "snooze")
        or not has_pending_proposal(core, state_dict)
        or approval_id != state_dict.get("approval_id")
        or current is None
        or current.proposal_id != state_dict.get("proposal_id")
    ):
        return None

    source = state_dict.get("proposal_source")
    active_trace_id = state_dict.get("active_trace_id")
    resolved_btn_id = _resolve_button_id(decision, button_id, list(state_dict.get("card_buttons") or []))
    state_dict["approval_id"] = None
    actor = str(approved_by or "touch_7inch")
    core_actor = "gesture_local_confirm" if actor.startswith("gesture") else "hdmi_local_confirm"

    def _emit_feedback() -> None:
        if on_feedback is not None and (active_trace_id or current.proposal_id):
            on_feedback(
                decision=decision,
                proposal_id=current.proposal_id,
                trace_id=active_trace_id,
                actor=actor,
                button_id=resolved_btn_id,
            )

    if decision == "snooze":
        append_history(state_dict, current.title, "SNOOZED")
        reset_kiosk_to_standby(core, state_dict)
        _emit_feedback()
        return {"type": "decision", "decision": "snooze", "proposal_id": current.proposal_id, "approved_by": actor}

    if source == "paired_proposal" and paired_proposals is not None:
        result = paired_proposals.decide_local(decision, current.proposal_id, approved_by=actor)
        if not result.get("ok"):
            if core.current_proposal() is current:
                core.reject_current()
            state_dict["status_banner"] = f"BLOCKED ({result.get('error', 'unavailable')})"
            set_card_expiry(state_dict, PROPOSAL_BLOCKED_TTL_S, reason="done")
            return None
        proposal_status = str((result.get("proposal") or {}).get("status") or "")
        if decision == "reject":
            if state_dict.get("proposal_id") == current.proposal_id:
                append_history(state_dict, current.title, "REJECTED")
                reset_kiosk_to_standby(core, state_dict)
            elif core.current_proposal() is current:
                core.reject_current()
        else:
            if core.current_proposal() is current:
                core.approve_current(core_actor)
            if proposal_status in ("executed", "rejected", "failed"):
                if state_dict.get("proposal_id") == current.proposal_id:
                    append_history(state_dict, current.title, proposal_status.upper())
                    reset_kiosk_to_standby(core, state_dict)
            elif proposal_status == "running_on_board":
                if state_dict.get("proposal_id") == current.proposal_id:
                    state_dict["status_banner"] = "DSH RUNNING"
                    set_card_expiry(state_dict, PROPOSAL_PENDING_EXEC_TTL_S, reason="done")
            else:
                if state_dict.get("proposal_id") == current.proposal_id:
                    state_dict["status_banner"] = "APPROVED"
                    set_card_expiry(state_dict, PROPOSAL_PENDING_EXEC_TTL_S, reason="done")
                append_history(state_dict, current.title, "APPROVED")
        _emit_feedback()
        return {"type": "decision", "decision": decision, "proposal_id": current.proposal_id, "approved_by": actor}

    if decision == "reject":
        core.reject_current()
        append_history(state_dict, current.title, "REJECTED")
        reset_kiosk_to_standby(core, state_dict)
    else:
        try:
            if core.approve_current(core_actor) is not current:
                return None
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            state_dict["status_banner"] = f"BLOCKED ({type(exc).__name__})"
            set_card_expiry(state_dict, PROPOSAL_BLOCKED_TTL_S, reason="done")
            return None
        append_history(state_dict, current.title, "APPROVED")
        if state_dict.get("voice_task"):
            reset_kiosk_to_standby(core, state_dict)
            _emit_feedback()
            return {
                "type": "host_command",
                "command": "dispatch_dsh",
                "proposal_id": current.proposal_id,
                "prompt": current.summary,
                "approved_by": actor,
            }
        reset_kiosk_to_standby(core, state_dict)
    _emit_feedback()
    return {"type": "decision", "decision": decision, "proposal_id": current.proposal_id, "approved_by": actor}


def apply_proactive_notice(
    core: Any,
    state_dict: dict[str, Any],
    notice: dict[str, Any] | None,
    *,
    banner: str,
    agent: str,
    scene: str,
) -> dict[str, Any] | None:
    if not notice or has_pending_proposal(core, state_dict):
        return None
    state_dict["proposal_title"] = notice["title"]
    state_dict["proposal_summary"] = notice["summary"]
    state_dict["action_type"] = "notify_only"
    state_dict["status_banner"] = banner
    set_card_expiry(state_dict, 12.0, reason="done")
    append_memory(state_dict, agent, notice["summary"], scene=scene)
    return {"type": "ui_navigate", "room": notice["room"]} if notice.get("room") else None


def project_paired_proposal(
    core: Any,
    state_dict: dict[str, Any],
    proposal: Any,
    action_proposal_cls: Any,
) -> bool:
    """Mirror a paired ProposalService item onto the 7-inch touchscreen card."""
    status = str(getattr(proposal, "status", ""))
    pid = str(getattr(proposal, "id", ""))
    if not pid:
        return False

    if status == "pending_approval":
        if core.kill_latched or state_dict.get("privacy_shield"):
            return False
        if has_pending_proposal(core, state_dict) and state_dict.get("proposal_id") != pid:
            return False
        state_dict["action_type"] = getattr(proposal, "action_type", "notify_only")
        state_dict["action_label"] = getattr(proposal, "action_label", "确认执行") or "确认执行"
        state_dict["provider"] = getattr(proposal, "provider", "paired_proposal")
        incoming_win = getattr(proposal, "window_title", "")
        if incoming_win:
            state_dict["window_title"] = incoming_win
        state_dict["evidence_frame_id"] = pid
        card = action_proposal_cls(
            proposal_id=pid,
            title=getattr(proposal, "title", "主动建议"),
            summary=getattr(proposal, "summary", ""),
            hid_actions=[],
            evidence_frame_id=pid,
        )
        display_proposal(core, state_dict, card, voice_task=False, proposal_source="paired_proposal")
        return True

    if state_dict.get("proposal_id") == pid:
        state_dict["approval_id"] = None
        if core.current_proposal() is not None and core.current_proposal().proposal_id == pid:
            core.reject_current()
        if status in ("executed", "rejected", "failed"):
            append_history(state_dict, getattr(proposal, "title", pid), status.upper())
            reset_kiosk_to_standby(core, state_dict)
            return True
        if core.kill_latched or state_dict.get("privacy_shield"):
            reset_kiosk_to_standby(core, state_dict)
            return True
        banner_map = {
            "approved": "APPROVED",
            "running_on_board": "DSH RUNNING",
        }
        state_dict["status_banner"] = banner_map.get(status, state_dict.get("status_banner", "STANDBY"))
        set_card_expiry(state_dict, PROPOSAL_PENDING_EXEC_TTL_S, reason="done")
        return True
    return False

"""Kiosk UI state helpers and unified single-card touchscreen approval bridge."""
from __future__ import annotations

import ipaddress
from pathlib import Path
import secrets
import time
from typing import Any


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
        "proposal_title": "早安~ 我已经准备好陪你工作啦",
        "proposal_summary": "我会默默记住你今天在忙的事情，顺手帮你整理报错、保存进度、汇总页面要点，并联动 DSH 替你分担后台任务。",
        "action_type": "standby",
        "action_label": "好的，就这么办",
        "scene": "idle",
        "memory_note": "",
        "pet_mood": "idle",
        "dispatch_to_dsh": False,
        "provider": "standby",
        "window_title": "我的桌面",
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
    """Strip sensitive desktop previews, memory text, and approval tokens for non-kiosk or private clients."""
    view = dict(state_dict)
    privacy = bool(view.get("privacy_shield"))
    if privacy:
        view["preview_b64"] = None
        view["approval_id"] = None
        view["window_title"] = "隐私保护中"
    if not is_local_kiosk:
        view["approval_id"] = None
        view["preview_b64"] = None
        view["memory_journal"] = []
        view["window_title"] = ""
        if view.get("proposal_source") == "paired_proposal" or privacy:
            view["proposal_summary"] = "请在设备本机触屏查看详情"
    return view


def display_proposal(
    core: Any,
    state_dict: dict[str, Any],
    prop: Any,
    *,
    voice_task: bool = False,
    proposal_source: str = "ws_card",
) -> None:
    core.replace_displayed(prop)
    state_dict["voice_task"] = voice_task
    state_dict["proposal_source"] = proposal_source
    state_dict.update(
        proposal_id=prop.proposal_id,
        approval_id=secrets.token_hex(16),
        proposal_title=prop.title,
        proposal_summary=prop.summary,
        status_banner="PENDING APPROVAL",
    )


def decide_displayed(
    core: Any,
    state_dict: dict[str, Any],
    decision: str,
    approval_id: str | None,
    *,
    paired_proposals: Any = None,
    approved_by: str = "touch_7inch",
) -> dict[str, Any] | None:
    """Consume the visible offer before any I/O. Never turn a blocked decision into approval."""
    current = core.current_proposal()
    if (
        decision not in ("approve", "reject")
        or not has_pending_proposal(core, state_dict)
        or approval_id != state_dict.get("approval_id")
        or current is None
        or current.proposal_id != state_dict.get("proposal_id")
    ):
        return None

    source = state_dict.get("proposal_source")
    state_dict["approval_id"] = None
    actor = str(approved_by or "touch_7inch")
    core_actor = "gesture_local_confirm" if actor.startswith("gesture") else "hdmi_local_confirm"

    if source == "paired_proposal" and paired_proposals is not None:
        result = paired_proposals.decide_local(decision, current.proposal_id, approved_by=actor)
        if not result.get("ok"):
            if core.current_proposal() is current:
                core.reject_current()
            state_dict["status_banner"] = f"BLOCKED ({result.get('error', 'unavailable')})"
            return None
        if decision == "reject":
            if core.current_proposal() is current:
                core.reject_current()
            state_dict["status_banner"] = "REJECTED"
            append_history(state_dict, current.title, "REJECTED")
        else:
            if core.current_proposal() is current:
                core.approve_current(core_actor)
            state_dict["status_banner"] = "APPROVED"
            append_history(state_dict, current.title, "APPROVED")
        return {"type": "decision", "decision": decision, "proposal_id": current.proposal_id, "approved_by": actor}

    if decision == "reject":
        core.reject_current()
        state_dict["status_banner"] = "REJECTED"
        append_history(state_dict, current.title, "REJECTED")
    else:
        try:
            if core.approve_current(core_actor) is not current:
                return None
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            state_dict["status_banner"] = f"BLOCKED ({type(exc).__name__})"
            return None
        state_dict["status_banner"] = "APPROVED"
        if state_dict.get("voice_task"):
            return {
                "type": "host_command",
                "command": "dispatch_dsh",
                "proposal_id": current.proposal_id,
                "prompt": current.summary,
                "approved_by": actor,
            }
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
    append_memory(state_dict, agent, notice["summary"], scene=scene)
    return {"type": "ui_navigate", "room": notice["room"]} if notice.get("room") else None


def project_paired_proposal(
    core: Any,
    state_dict: dict[str, Any],
    proposal: Any,
    action_proposal_cls: Any,
) -> bool:
    """Mirror a paired ProposalService item onto the 7-inch touchscreen card."""
    if core.kill_latched or state_dict.get("privacy_shield"):
        return False

    status = str(getattr(proposal, "status", ""))
    pid = str(getattr(proposal, "id", ""))
    if not pid:
        return False

    if status == "pending_approval":
        if has_pending_proposal(core, state_dict) and state_dict.get("proposal_id") != pid:
            return False
        state_dict["action_type"] = getattr(proposal, "action_type", "notify_only")
        state_dict["action_label"] = getattr(proposal, "action_label", "确认执行") or "确认执行"
        state_dict["provider"] = getattr(proposal, "provider", "paired_proposal")
        state_dict["window_title"] = getattr(proposal, "window_title", "") or state_dict.get("window_title", "我的桌面")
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
        banner_map = {
            "approved": "APPROVED",
            "running_on_board": "DSH RUNNING",
            "executed": "EXECUTED",
            "rejected": "REJECTED",
            "failed": "FAILED",
        }
        state_dict["status_banner"] = banner_map.get(status, state_dict.get("status_banner", "STANDBY"))
        if status in ("executed", "rejected", "failed"):
            append_history(state_dict, getattr(proposal, "title", pid), status.upper())
        return True
    return False

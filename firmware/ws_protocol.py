"""WebSocket message dispatch extracted from hdmi_server.py."""
from __future__ import annotations

import asyncio
import base64
import io
import time
from typing import Any, Callable
import numpy as np
from PIL import Image

if __package__:
    from .agent_core import ActionProposal
    from .hub_actions import VOICE_ROUTE_MAP, apply_voice_response
    from .kiosk_state import mark_pc_seen, reset_kiosk_to_standby
else:
    from agent_core import ActionProposal
    from hub_actions import VOICE_ROUTE_MAP, apply_voice_response
    from kiosk_state import mark_pc_seen, reset_kiosk_to_standby


async def handle_ws_message(
    websocket: Any,
    data: dict[str, Any],
    *,
    core: Any,
    state_dict: dict[str, Any],
    bpu: Any,
    ocr_reviewer: Any,
    director: Any,
    follow_service: Any,
    servo_owner: Any,
    camera_owner: Any = None,
    voice_client: Any,
    local_kiosk: Callable[[Any], bool],
    display_proposal: Callable[..., None],
    decide_displayed: Callable[[Any, Any], dict[str, Any] | None],
    apply_turntable: Callable[[str], None],
    sync_turntable: Callable[[], None],
    sync_character: Callable[[], None],
    append_history: Callable[[str, str], None],
    append_memory: Callable[..., None],
    broadcast_json: Callable[[dict[str, Any]], Any],
    broadcast_state: Callable[[], Any],
) -> None:
    # Plaintext WebSocket writes from remote/unauthenticated clients are disabled.
    # Remote hosts and plugins must use encrypted paired HTTP (`/api/proactive` or `/api/bridge`).
    if not local_kiosk(websocket):
        return
    mtype = data.get("type")

    if mtype == "host_heartbeat":
        mark_pc_seen(state_dict)
        state_dict["window_title"] = data.get("window_title", state_dict["window_title"])
        state_dict["privacy_shield"] = bool(data.get("privacy_shield", state_dict["privacy_shield"]))
        if data.get("preview_b64") and not state_dict["privacy_shield"]:
            state_dict["preview_b64"] = data["preview_b64"]
        if state_dict["privacy_shield"]:
            state_dict["approval_id"] = None
            core.reject_current()
            state_dict["preview_b64"] = None
            state_dict["status_banner"] = "PRIVACY SHIELD"
            state_dict["pet_mood"] = "privacy"
            if camera_owner is not None:
                camera_owner.enforce_safety(reason="隐私护盾开启，强制关闭摄像头")
                state_dict["camera_control"] = camera_owner.status()
            elif follow_service.mode == "auto":
                follow_service.set_mode("idle")
            servo_owner.set_angle(145, source="agent", force=True)
        elif servo_owner.angle == 145:
            servo_owner.center(source="agent", force=True)
        sync_turntable()
        await broadcast_state()
        return

    if mtype == "proactive_proposal":
        pid = data.get("proposal_id") or data.get("evidence_frame_id")
        if not isinstance(pid, str) or not pid.strip() or core.kill_latched or state_dict["privacy_shield"]:
            return
        rgb_arr = None
        if data.get("thumb_b64"):
            img = Image.open(io.BytesIO(base64.b64decode(data["thumb_b64"]))).convert("RGB")
            rgb_arr = np.asarray(img)
            if bpu is not None:
                res = bpu.infer_rgb_array(rgb_arr)
                state_dict["bpu_ms"] = res.latency_ms
                state_dict["bpu_fps"] = round(1000.0 / max(res.latency_ms, 0.1), 1)
        obs = await asyncio.to_thread(
            ocr_reviewer.record_frame,
            data.get("window_title", "Desktop"),
            rgb_arr,
            data.get("summary", ""),
        )
        if core.kill_latched or state_dict["privacy_shield"]:
            return
        edge = dict(state_dict.get("edge_ai", {}))
        edge["offline_ocr_ready"] = ocr_reviewer.ocr_ready
        edge["last_ocr_ms"] = obs.ocr_ms
        edge["last_ocr_preview"] = obs.summary[:60]
        state_dict["edge_ai"] = edge
        mark_pc_seen(state_dict)
        state_dict["proposal_title"] = data.get("title", "Proactive Suggestion")
        incoming_summary = data.get("summary", "")
        if obs.ocr_lines and data.get("provider") in ("local_heuristic", "pc_host", None):
            state_dict["proposal_summary"] = f"[板端离线识别 · {obs.category}] {obs.summary}"
        else:
            state_dict["proposal_summary"] = incoming_summary
        state_dict["action_type"] = data.get("action_type", "notify_only")
        state_dict["action_label"] = data.get("action_label") or "好的，就这么办"
        state_dict["scene"] = data.get("scene", "general")
        state_dict["memory_note"] = data.get("memory_note", "")
        state_dict["pet_mood"] = data.get("pet_mood", "thinking")
        state_dict["dispatch_to_dsh"] = bool(data.get("dispatch_to_dsh", False))
        state_dict["provider"] = data.get("provider", "pc_host")
        state_dict["window_title"] = data.get("window_title", "Desktop")
        state_dict["diff_pct"] = round(float(data.get("diff_ratio", 0.0)) * 100.0, 1)
        state_dict["evidence_frame_id"] = data.get("evidence_frame_id", "-")
        if data.get("preview_b64") or data.get("thumb_b64"):
            state_dict["preview_b64"] = data.get("preview_b64") or data.get("thumb_b64")
        if isinstance(data.get("memory_journal"), list) and data["memory_journal"]:
            state_dict["memory_journal"] = data["memory_journal"][:15]
        else:
            append_memory(
                str(data.get("provider") or "中枢智能"),
                state_dict["memory_note"] or f"{state_dict['window_title'][:18]} · {state_dict['proposal_title'][:28]}",
                scene=state_dict["scene"],
            )
        display_proposal(ActionProposal(
            proposal_id=pid,
            title=state_dict["proposal_title"],
            summary=state_dict["proposal_summary"],
            hid_actions=data.get("hid_actions", []),
            evidence_frame_id=state_dict["evidence_frame_id"],
        ))
        sync_turntable()
        await broadcast_state()
        return

    if mtype == "memory_sync":
        if isinstance(data.get("memory_journal"), list):
            state_dict["memory_journal"] = data["memory_journal"][:15]
        if isinstance(data.get("memory_stats"), dict):
            state_dict["memory_stats"] = data["memory_stats"]
        await broadcast_state()
        return

    if mtype == "taskboard_sync":
        tasks = data.get("tasks")
        if isinstance(tasks, list):
            state_dict["taskboard"] = tasks[:16]
            if any(str(t.get("status", "")).lower() in ("done", "completed") for t in tasks[:3]):
                state_dict["pet_mood"] = "happy"
                state_dict["active_skit"] = "task_done"
                state_dict["skit_nonce"] = int(state_dict.get("skit_nonce", 0)) + 1
        await broadcast_state()
        return

    if mtype == "dsh_task_queued":
        tb = list(state_dict.get("taskboard", []))
        tb.insert(0, {
            "id": data.get("status", f"dsh-{int(time.time())}"),
            "title": str(data.get("prompt", "DSH 后台任务"))[:48],
            "status": "queued",
            "source": "7inch_touch",
        })
        state_dict["taskboard"] = tb[:16]
        state_dict["status_banner"] = "DSH TASK QUEUED"
        state_dict["pet_mood"] = "working"
        append_history(str(data.get("prompt", "DSH 派活"))[:28], "QUEUED")
        await broadcast_state()
        return

    if mtype == "pet_state_update":
        if data.get("pet_mood"):
            state_dict["pet_mood"] = str(data["pet_mood"])
        if data.get("turntable"):
            apply_turntable(str(data["turntable"]))
        if data.get("status_banner"):
            state_dict["status_banner"] = str(data["status_banner"])
        await broadcast_state()
        return

    if mtype == "edge_ai_telemetry":
        edge = dict(state_dict.get("edge_ai", {}))
        edge.update({k: v for k, v in data.items() if k != "type"})
        state_dict["edge_ai"] = edge
        if isinstance(data.get("user_present"), bool):
            state_dict["user_present"] = data["user_present"]
        await broadcast_state()
        return

    if mtype == "post_action_result":
        if state_dict["approval_id"] or data.get("proposal_id") != state_dict["proposal_id"]:
            return
        tag = "VERIFIED" if bool(data.get("post_action_verified")) else "EXECUTED"
        append_history(state_dict["proposal_title"] or str(data.get("proposal_id")), tag)
        reset_kiosk_to_standby(core, state_dict)
        await broadcast_state()
        return

    if mtype == "ui_decision":
        if not local_kiosk(websocket):
            return
        btn_id = data.get("button_id")
        try:
            decision = decide_displayed(data.get("decision"), data.get("approval_id"), button_id=btn_id)
        except TypeError:
            decision = decide_displayed(data.get("decision"), data.get("approval_id"))
        if decision is not None:
            await broadcast_json(decision)
        await broadcast_state()
        return

    if mtype == "ui_command":
        cmd = data.get("command", "")
        if cmd == "bpu_scan" and bpu is not None and state_dict.get("preview_b64"):
            img = Image.open(io.BytesIO(base64.b64decode(state_dict["preview_b64"]))).convert("RGB")
            res = bpu.infer_rgb_array(np.asarray(img))
            state_dict["bpu_ms"] = res.latency_ms
            state_dict["bpu_fps"] = round(1000.0 / max(res.latency_ms, 0.1), 1)
            state_dict["status_banner"] = f"BPU SCAN {res.latency_ms}ms"
            await broadcast_state()
        elif cmd in ("turntable_left", "turntable_right", "turntable_center", "turntable_nod", "turntable_privacy"):
            apply_turntable(cmd)
            await broadcast_state()
        elif cmd in ("toggle_privacy", "capture_now", "search_memory", "calendar_month") and local_kiosk(websocket):
            forward = {"type": "host_command", "command": cmd}
            for extra in ("query", "scene", "text", "prompt"):
                if extra in data:
                    forward[extra] = data[extra]
            await broadcast_json(forward)
        return

    if mtype == "ui_touch_event":
        if not local_kiosk(websocket):
            return
        director.handle_event({"topic": "input.touch", "action": data.get("action", "")})
        sync_character()
        await broadcast_state()
        return

    if mtype == "voice_control":
        if not local_kiosk(websocket):
            return
        act = str(data.get("action") or "")
        ep = VOICE_ROUTE_MAP.get(act)
        if ep:
            res = await asyncio.to_thread(voice_client.post_sync, ep, data)
            apply_voice_response(act, res, director)
            sync_character()
            await broadcast_state()
        return

    if mtype == "character_state":
        if not local_kiosk(websocket):
            return
        st = str(data.get("state") or "IDLE").upper()
        director.set_state(st, reason="ws_ui", hold_s=data.get("hold_s"), line=str(data.get("line", "")))
        sync_character()
        await broadcast_state()
        return

    if mtype == "reset_kill_latch" and local_kiosk(websocket):
        core.reset_kill_latch()
        reset_kiosk_to_standby(core, state_dict, status_banner="STANDBY")
        await broadcast_state()

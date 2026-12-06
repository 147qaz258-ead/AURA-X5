"""AURA-X5 V3 HDMI Edition: 60 FPS Web UI Server + WebSocket + Real NV12 BPU + Bidirectional PC Control.
Serves aura_x5/ui_web/index.html on http://0.0.0.0:8080 and WebSocket on ws://0.0.0.0:8765.
Supports 7.0" (800x480) capacitive touch and bidirectional PC-screen proactive workflows.
"""
import asyncio
import base64
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import sys
import threading
import time
import numpy as np
from PIL import Image
import websockets

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "firmware"))
from agent_core import ActionProposal, SafetyGatedAgentCore
from bpu_vision import BPUUnavailableError, RDKX5BPUService
from sensor_hub import probe_connected_hardware
from turntable_controller import TurntableController

UI_DIR = ROOT / "ui_web"
CANDIDATE_BPU_MODELS = (
    "/app/pydev_demo/02_detection_sample/02_ultralytics_yolo11/yolo11n_detect_bayese_640x640_nv12.bin",
    "/app/model/basic/yolov12n_detect_bayese_640x640_nv12_modified.bin",
    "/app/model/basic/mobilenetv2_224x224_nv12.bin",
)
CLIENTS = set()
core = SafetyGatedAgentCore()
turntable = TurntableController()

bpu = None
active_model_path = None
for candidate in CANDIDATE_BPU_MODELS:
    if Path(candidate).exists():
        try:
            bpu = RDKX5BPUService(candidate)
            active_model_path = Path(candidate).name
            break
        except BPUUnavailableError:
            continue

state_dict = {
    "type": "ui_state",
    "connected_pc": False,
    "proposal_title": "早安~ 我已经准备好陪你工作啦",
    "proposal_summary": "我会默默记住你今天在忙的事情，顺手帮你整理报错、保存进度、汇总页面要点，联通多个小助手一起替你分担。",
    "action_type": "standby",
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
        {"time": time.strftime("%H:%M"), "agent": "记忆管家", "text": "桌面陪伴已上线，开始记录今日工作流"}
    ],
    "turntable_connected": turntable.is_connected,
    "turntable_angle": turntable.target_angle,
    "telemetry": probe_connected_hardware().to_dict(),
}


def read_soc_temp_c():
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


def append_history(title: str, status: str) -> None:
    stamp = time.strftime("%H:%M:%S")
    hist = list(state_dict.get("history", []))
    hist.insert(0, f"[{stamp}] {status}: {title[:36]}")
    state_dict["history"] = hist[:4]


def append_memory(agent: str, text: str) -> None:
    stamp = time.strftime("%H:%M")
    journal = list(state_dict.get("memory_journal", []))
    if journal and journal[0].get("text") == text:
        return
    journal.insert(0, {"time": stamp, "agent": agent, "text": text[:64]})
    state_dict["memory_journal"] = journal[:8]


def start_http_server(port: int = 8080):
    handler = partial(SimpleHTTPRequestHandler, directory=str(UI_DIR))
    for candidate_port in (port, 18080, 18081):
        try:
            srv = ThreadingHTTPServer(("0.0.0.0", candidate_port), handler)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            return srv, candidate_port
        except OSError:
            continue
    raise OSError(f"Unable to bind HTTP UI server on ports {port}/18080/18081")


async def broadcast_json(obj: dict):
    if not CLIENTS:
        return
    payload = json.dumps(obj, ensure_ascii=False)
    await asyncio.gather(*(c.send(payload) for c in list(CLIENTS)), return_exceptions=True)


async def broadcast_state():
    state_dict["soc_temp_c"] = read_soc_temp_c()
    state_dict["kill_latched"] = core.kill_latched
    await broadcast_json(state_dict)


async def broadcast_decision(decision: str, proposal_id: str = None, action_type: str = None):
    await broadcast_json({
        "type": "decision",
        "decision": decision,
        "proposal_id": proposal_id,
        "action_type": action_type,
    })


async def ws_handler(websocket):
    CLIENTS.add(websocket)
    state_dict["soc_temp_c"] = read_soc_temp_c()
    await websocket.send(json.dumps(state_dict, ensure_ascii=False))
    try:
        async for raw in websocket:
            data = json.loads(raw)
            mtype = data.get("type")

            if mtype == "host_heartbeat":
                state_dict["connected_pc"] = True
                state_dict["window_title"] = data.get("window_title", state_dict["window_title"])
                state_dict["privacy_shield"] = bool(data.get("privacy_shield", False))
                if data.get("preview_b64") and not state_dict["privacy_shield"]:
                    state_dict["preview_b64"] = data["preview_b64"]
                if state_dict["privacy_shield"]:
                    state_dict["preview_b64"] = None
                    state_dict["status_banner"] = "PRIVACY SHIELD"
                    turntable.turn_away_privacy()
                else:
                    if turntable.target_angle == 145:
                        turntable.face_user()
                state_dict["turntable_angle"] = turntable.target_angle
                state_dict["turntable_connected"] = turntable.is_connected
                await broadcast_state()

            elif mtype == "proactive_proposal":
                if bpu is not None and data.get("thumb_b64"):
                    raw_img = base64.b64decode(data["thumb_b64"])
                    img = Image.open(io.BytesIO(raw_img)).convert("RGB")
                    res = bpu.infer_rgb_array(np.asarray(img))
                    state_dict["bpu_ms"] = res.latency_ms
                    state_dict["bpu_fps"] = round(1000.0 / max(res.latency_ms, 0.1), 1)

                state_dict["connected_pc"] = True
                state_dict["privacy_shield"] = False
                state_dict["proposal_title"] = data.get("title", "Proactive Suggestion")
                state_dict["proposal_summary"] = data.get("summary", "")
                state_dict["action_type"] = data.get("action_type", "notify_only")
                state_dict["window_title"] = data.get("window_title", "Desktop")
                state_dict["diff_pct"] = round(float(data.get("diff_ratio", 0.0)) * 100.0, 1)
                state_dict["evidence_frame_id"] = data.get("evidence_frame_id", "-")
                if data.get("preview_b64") or data.get("thumb_b64"):
                    state_dict["preview_b64"] = data.get("preview_b64") or data.get("thumb_b64")
                state_dict["status_banner"] = "PENDING APPROVAL"
                agent_map = {
                    "hid_ctrl_s": "编程助手",
                    "inspect_error": "排错助手",
                    "summarize_page": "速读秘书",
                    "focus_break": "健康管家",
                }
                agent_name = agent_map.get(state_dict["action_type"], "记忆管家")
                append_memory(agent_name, f"{state_dict['window_title'][:18]} · {state_dict['proposal_title'][:28]}")
                prop = ActionProposal(
                    proposal_id=state_dict["evidence_frame_id"],
                    title=state_dict["proposal_title"],
                    summary=state_dict["proposal_summary"],
                    hid_actions=data.get("hid_actions", []),
                    evidence_frame_id=state_dict["evidence_frame_id"],
                )
                core.submit_proposal(prop)
                turntable.nod_notice()
                state_dict["turntable_angle"] = turntable.target_angle
                await broadcast_state()

            elif mtype == "post_action_result":
                verified = bool(data.get("post_action_verified"))
                tag = "VERIFIED" if verified else "EXECUTED"
                state_dict["status_banner"] = f"{tag} · POST-CHECK"
                append_history(state_dict["proposal_title"], tag)
                await broadcast_state()

            elif mtype == "ui_decision":
                dec = data.get("decision")
                cur = core.current_proposal()
                pid = cur.proposal_id if cur else state_dict["evidence_frame_id"]
                atype = state_dict["action_type"]
                if dec == "approve":
                    try:
                        core.approve_current("hdmi_local_confirm")
                        state_dict["status_banner"] = "APPROVED · EXECUTING"
                    except OSError:
                        # No USB OTG /dev/hidg0 attached; allow networked PC host executor
                        state_dict["status_banner"] = "APPROVED · PC EXEC"
                    except RuntimeError as exc:
                        state_dict["status_banner"] = f"BLOCKED ({type(exc).__name__})"
                else:
                    core.reject_current()
                    state_dict["status_banner"] = "REJECTED"
                    append_history(state_dict["proposal_title"], "REJECTED")
                await broadcast_state()
                await broadcast_decision(dec, pid, atype)

            elif mtype == "ui_command":
                cmd = data.get("command", "")
                if cmd == "bpu_scan" and bpu is not None and state_dict.get("preview_b64"):
                    raw_img = base64.b64decode(state_dict["preview_b64"])
                    img = Image.open(io.BytesIO(raw_img)).convert("RGB")
                    res = bpu.infer_rgb_array(np.asarray(img))
                    state_dict["bpu_ms"] = res.latency_ms
                    state_dict["bpu_fps"] = round(1000.0 / max(res.latency_ms, 0.1), 1)
                    state_dict["status_banner"] = f"BPU SCAN {res.latency_ms}ms"
                    await broadcast_state()
                elif cmd in ("turntable_left", "turntable_right", "turntable_center", "turntable_nod", "turntable_privacy"):
                    if cmd == "turntable_left":
                        turntable.look_left()
                    elif cmd == "turntable_right":
                        turntable.look_right()
                    elif cmd == "turntable_center":
                        turntable.face_user()
                    elif cmd == "turntable_nod":
                        turntable.nod_notice()
                    elif cmd == "turntable_privacy":
                        turntable.turn_away_privacy()
                    state_dict["turntable_angle"] = turntable.target_angle
                    state_dict["turntable_connected"] = turntable.is_connected
                    await broadcast_state()
                else:
                    await broadcast_json({"type": "host_command", "command": cmd})

            elif mtype == "reset_kill_latch":
                core.reset_kill_latch()
                state_dict["status_banner"] = "STANDBY"
                await broadcast_state()
    finally:
        CLIENTS.discard(websocket)


async def telemetry_loop():
    while True:
        await asyncio.sleep(3.0)
        await broadcast_state()


async def main():
    _, bound_http_port = start_http_server(18080)
    print(f"AURA-X5 V3 HDMI UI: http://0.0.0.0:{bound_http_port} | WS: ws://0.0.0.0:8765 | BPU={active_model_path}")
    async with websockets.serve(ws_handler, "0.0.0.0", 8765):
        await telemetry_loop()


if __name__ == "__main__":
    asyncio.run(main())

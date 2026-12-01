"""AURA-X5 V2/V3 HDMI Edition: 60 FPS Web UI Server + WebSocket + BPU + Safety Gate.
Serves aura_x5/ui_web/index.html on http://127.0.0.1:8080 and WebSocket on ws://0.0.0.0:8765.
Supports both 7.0" (800x480) capacitive touch and desktop monitors.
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

UI_DIR = ROOT / "ui_web"
DEFAULT_BPU_MODEL = "/app/pydev_demo/02_detection_sample/02_ultralytics_yolo11/yolo11n_detect_bayese_640x640_nv12.bin"
CLIENTS = set()
core = SafetyGatedAgentCore()

try:
    bpu = RDKX5BPUService(DEFAULT_BPU_MODEL)
except BPUUnavailableError:
    bpu = None

state_dict = {
    "type": "ui_state",
    "connected_pc": False,
    "proposal_title": "AURA-X5 V3 就绪",
    "proposal_summary": "等待 PC 端主动上下文连接。支持 7.0\" 电容触控 / EC11 旋钮 / Kill-Switch / 键盘 Enter & Esc 审批。",
    "evidence_frame_id": "idle",
    "status_banner": "STANDBY",
    "kill_latched": False,
    "bpu_ms": None,
    "bpu_fps": None,
    "soc_temp_c": None,
    "privacy_mic_on": None,
    "user_present": None,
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


def start_http_server(port: int = 8080):
    handler = partial(SimpleHTTPRequestHandler, directory=str(UI_DIR))
    srv = ThreadingHTTPServer(("0.0.0.0", port), handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


async def broadcast_state():
    state_dict["soc_temp_c"] = read_soc_temp_c()
    state_dict["kill_latched"] = core.kill_latched
    if not CLIENTS:
        return
    payload = json.dumps(state_dict, ensure_ascii=False)
    await asyncio.gather(*(c.send(payload) for c in list(CLIENTS)), return_exceptions=True)


async def broadcast_decision(decision: str):
    payload = json.dumps({"type": "decision", "decision": decision})
    await asyncio.gather(*(c.send(payload) for c in list(CLIENTS)), return_exceptions=True)


async def ws_handler(websocket):
    CLIENTS.add(websocket)
    await websocket.send(json.dumps(state_dict, ensure_ascii=False))
    try:
        async for raw in websocket:
            data = json.loads(raw)
            mtype = data.get("type")
            if mtype == "proactive_proposal":
                if bpu is not None and data.get("thumb_b64"):
                    raw_img = base64.b64decode(data["thumb_b64"])
                    h, w = int(bpu.input_shape[2]), int(bpu.input_shape[3])
                    img = Image.open(io.BytesIO(raw_img)).convert("RGB").resize((w, h))
                    arr = np.ascontiguousarray(np.asarray(img, dtype=np.uint8).transpose(2, 0, 1)[None, ...])
                    res = bpu.infer_chw_uint8(arr)
                    state_dict["bpu_ms"] = res.latency_ms
                    state_dict["bpu_fps"] = round(1000.0 / max(res.latency_ms, 0.1), 1)

                state_dict["connected_pc"] = True
                state_dict["proposal_title"] = data.get("title", "Proactive Suggestion")
                state_dict["proposal_summary"] = data.get("summary", "")
                state_dict["evidence_frame_id"] = data.get("evidence_frame_id", "-")
                state_dict["status_banner"] = "PENDING APPROVAL"
                prop = ActionProposal(
                    proposal_id=state_dict["evidence_frame_id"],
                    title=state_dict["proposal_title"],
                    summary=state_dict["proposal_summary"],
                    hid_actions=data.get("hid_actions", []),
                    evidence_frame_id=state_dict["evidence_frame_id"],
                )
                core.submit_proposal(prop)
                await broadcast_state()
            elif mtype == "ui_decision":
                dec = data.get("decision")
                if dec == "approve":
                    try:
                        core.approve_current("hdmi_local_confirm")
                        state_dict["status_banner"] = "APPROVED"
                    except (OSError, RuntimeError) as exc:
                        state_dict["status_banner"] = f"APPROVED ({type(exc).__name__})"
                else:
                    core.reject_current()
                    state_dict["status_banner"] = "REJECTED"
                await broadcast_state()
                await broadcast_decision(dec)
            elif mtype == "reset_kill_latch":
                core.reset_kill_latch()
                state_dict["status_banner"] = "STANDBY"
                await broadcast_state()
    finally:
        CLIENTS.discard(websocket)


async def main():
    start_http_server(8080)
    print("AURA-X5 V3 HDMI UI: http://127.0.0.1:8080 | WS: ws://0.0.0.0:8765")
    async with websockets.serve(ws_handler, "0.0.0.0", 8765):
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())

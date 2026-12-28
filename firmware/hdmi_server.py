"""AURA-X5 V3 HDMI Edition:
60 FPS Web UI Server + WebSocket + Real NV12 BPU + Paired Proposal/Calendar Host.
Serves aura_x5/ui_web/index.html on http://0.0.0.0:18080 (fallback 8080/18081)
and WebSocket on ws://0.0.0.0:8765.
"""
import asyncio
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time
import websockets

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "firmware"))
from agent_core import ActionProposal, SafetyGatedAgentCore
from agent_hub import AgentHubHTTP, AgentHubService
from body_tools import BodyAtomicTools, BodyToolsHTTP, build_body_atomic_tools, forward_director_signal, notify_dsh_wake, should_wake_dsh_for_event
from bpu_vision import BPUUnavailableError, RDKX5BPUService
from calendar_sync import CalendarHTTP, CalendarSync
from character_director import CharacterDirector, VoiceControlClient
from discovery_beacon import start_discovery_beacon
from edge_ocr_reviewer import EdgeOCRReviewer
from face_follow import CameraController, FaceFollowHTTP, FaceFollowService, ServoController
from hub_actions import apply_turntable_action, create_hub_capability_registry, dispatch_voice_http, execute_hub_action
from kiosk_state import (
    append_history as _append_history, append_memory as _append_memory,
    build_initial_state, decide_displayed, display_proposal, expire_kiosk_card, has_pending_proposal,
    is_local_kiosk_ws, is_private_client_ip, is_same_origin_local_request, mark_pc_seen,
    project_paired_proposal, read_soc_temp_c, refresh_connected_pc, sanitize_state_for_client,
)
from paired_bridge import PairedBridgeHTTP, PairedBridgeService
from proposal_rpc import ProposalHTTP, ProposalService
from screen_ocr import MAX_REQUEST_BYTES, ScreenOCRProcessor
from sensor_hub import probe_connected_hardware
from turntable_controller import NativePWMBackend, TurntableController
from ws_protocol import handle_ws_message

UI_DIR = ROOT / "ui_web"
CANDIDATE_BPU_MODELS = (
    "/app/pydev_demo/02_detection_sample/02_ultralytics_yolo11/yolo11n_detect_bayese_640x640_nv12.bin",
    "/app/model/basic/yolov12n_detect_bayese_640x640_nv12_modified.bin",
    "/app/model/basic/mobilenetv2_224x224_nv12.bin",
)
CLIENTS = set()
core = SafetyGatedAgentCore()
turntable = TurntableController(native_backend=NativePWMBackend())
# Single servo owner. Manual web control, agent gestures and face-follow share it.
servo_owner = ServoController(turntable, blocked=lambda: core.kill_latched)
follow_service = FaceFollowService(servo_owner)
camera_owner = CameraController(follow_service, blocked=lambda: core.kill_latched or bool(state_dict.get("privacy_shield")))
ocr_reviewer = EdgeOCRReviewer()
screen_ocr_processor = ScreenOCRProcessor()
voice_client = VoiceControlClient()
MAIN_LOOP = None
ACTIVE_PROPOSALS: ProposalService | None = None
ACTIVE_CALENDAR: CalendarSync | None = None
ACTIVE_BODY_TOOLS: BodyAtomicTools | None = None


def _schedule_coro(coro):
    if MAIN_LOOP is not None and MAIN_LOOP.is_running():
        asyncio.run_coroutine_threadsafe(coro, MAIN_LOOP)
    else:
        coro.close()


def _sync_turntable_state() -> None:
    state_dict["turntable_angle"] = servo_owner.angle
    state_dict["turntable_connected"] = servo_owner.available
    state_dict["turntable_status"] = servo_owner.status()


def _sync_character_state(snap: dict | None = None) -> None:
    c_snap = snap or director.snapshot()
    state_dict["character"] = c_snap
    state_dict["pet_mood"] = c_snap.get("pet_mood", state_dict.get("pet_mood", "idle"))
    state_dict["voice"] = c_snap.get("voice", {})
    state_dict["gesture"] = c_snap.get("gesture", {})
    edge = dict(state_dict.get("edge_ai", {}))
    edge["local_llm_ready"] = bool(c_snap.get("voice", {}).get("online", False))
    state_dict["edge_ai"] = edge
    _sync_turntable_state()


def _on_director_change(snap: dict) -> None:
    _sync_character_state(snap)
    _schedule_coro(broadcast_state())


def _on_director_ui_effect(msg: dict) -> None:
    _schedule_coro(broadcast_json(msg))


director = CharacterDirector(
    servo_owner=servo_owner,
    voice_client=voice_client,
    on_change=_on_director_change,
    on_ui_effect=_on_director_ui_effect,
)

bpu = None
active_model_path = None


def ensure_hardware_ready() -> None:
    """Probe optional onboard BPU runtime lazily instead of hard-failing at import time."""
    global bpu, active_model_path
    if bpu is not None:
        return
    for candidate in CANDIDATE_BPU_MODELS:
        if Path(candidate).exists():
            try:
                bpu = RDKX5BPUService(candidate)
                active_model_path = Path(candidate).name
                state_dict["bpu_model"] = active_model_path
                break
            except BPUUnavailableError:
                continue


state_dict = build_initial_state(
    active_model_path=active_model_path,
    ocr_ready=ocr_reviewer.ocr_ready,
    servo_owner=servo_owner,
    telemetry_dict=probe_connected_hardware().to_dict(),
    director_snap=director.snapshot(),
)
if os.environ.get("AURA_LAZY_HW_INIT", "0") != "1":
    ensure_hardware_ready()


def append_history(title: str, status: str) -> None:
    _append_history(state_dict, title, status)


def append_memory(agent: str, text: str, scene: str = "general") -> None:
    _append_memory(state_dict, agent, text, scene=scene)


def _apply_turntable_action(cmd: str) -> None:
    apply_turntable_action(
        cmd,
        director=director,
        follow_service=follow_service,
        servo_owner=servo_owner,
        sync_turntable=_sync_turntable_state,
    )


def _has_pending_proposal() -> bool:
    return has_pending_proposal(core, state_dict)


def _local_kiosk(websocket) -> bool:
    return is_local_kiosk_ws(websocket)


def _display_proposal(prop, *, voice_task: bool = False, proposal_source: str = "ws_card"):
    display_proposal(core, state_dict, prop, voice_task=voice_task, proposal_source=proposal_source)


def _record_kiosk_feedback(**kwargs) -> None:
    if ACTIVE_BODY_TOOLS is not None:
        ACTIVE_BODY_TOOLS.record_kiosk_feedback(**kwargs)


def _decide_displayed(decision, approval_id, approved_by: str = "touch_7inch", button_id: str | None = None):
    return decide_displayed(
        core,
        state_dict,
        decision,
        approval_id,
        paired_proposals=ACTIVE_PROPOSALS,
        approved_by=approved_by,
        on_feedback=_record_kiosk_feedback,
        button_id=button_id,
    )


def _on_paired_proposal_update(proposal) -> None:
    if project_paired_proposal(core, state_dict, proposal, ActionProposal):
        _schedule_coro(broadcast_state())


def _on_pc_activity() -> None:
    if mark_pc_seen(state_dict):
        _schedule_coro(broadcast_state())


async def _offer_voice_task(prompt):
    if core.kill_latched or state_dict["privacy_shield"]:
        return
    pid = "voice-" + secrets.token_hex(16)
    _display_proposal(ActionProposal(pid, "交给 DSH 处理", prompt, [], pid), voice_task=True)
    state_dict.update(action_type="dispatch_dsh", action_label="批准派发", evidence_frame_id=pid)
    await broadcast_state()


hub_capabilities = create_hub_capability_registry(
    get_core=lambda: core,
    state_dict=state_dict,
    director=director,
    follow_service=follow_service,
    servo_owner=servo_owner,
    camera_owner=camera_owner,
    voice_client=voice_client,
    schedule_coro=_schedule_coro,
    broadcast_json=lambda obj: broadcast_json(obj),
    broadcast_state=lambda: broadcast_state(),
    sync_character=_sync_character_state,
    sync_turntable=_sync_turntable_state,
    offer_voice_task=_offer_voice_task,
    clear_voice_temp_follow=lambda: None,
)


def _execute_hub_action(action: dict) -> dict:
    return execute_hub_action(action, registry=hub_capabilities)


def open_calendar():
    return CalendarSync(os.environ.get("AURA_CALENDAR_DIR", Path.home() / ".local/state/aura_x5"))


def start_http_server(port: int = 8080, *, calendar=None):
    global ACTIVE_PROPOSALS, ACTIVE_CALENDAR, ACTIVE_BODY_TOOLS
    paired_calendar = calendar if calendar is not None else open_calendar()
    if getattr(paired_calendar, "on_activity", None) is None:
        paired_calendar.on_activity = _on_pc_activity
    ACTIVE_CALENDAR = paired_calendar
    paired_proposals = ProposalService(
        paired_calendar,
        lambda: state_dict["privacy_shield"] or core.kill_latched,
        on_update=_on_paired_proposal_update,
        on_pc_activity=_on_pc_activity,
    )
    ACTIVE_PROPOSALS = paired_proposals
    bridge_service = PairedBridgeService(
        paired_calendar, paired_proposals, state_dict=state_dict, core=core,
        follow_service=follow_service, servo_owner=servo_owner, camera_owner=camera_owner, apply_turntable=_apply_turntable_action,
        sync_turntable=_sync_turntable_state, append_history=append_history,
        schedule_broadcast=lambda: _schedule_coro(broadcast_state()),
    )
    agent_hub_service = AgentHubService(
        calendar_sync=paired_calendar, proposals=paired_proposals, state_dict=state_dict,
        director=director, follow_service=follow_service, servo_owner=servo_owner,
        camera_owner=camera_owner, hub_capabilities=hub_capabilities, voice_client=voice_client,
        schedule_coro=_schedule_coro, broadcast_json=broadcast_json, broadcast_state=broadcast_state,
    )
    body_tools_service = build_body_atomic_tools(
        core=core, state_dict=state_dict, calendar=paired_calendar, agent_hub=agent_hub_service,
        hub_capabilities=hub_capabilities, director=director,
        on_screen_changed=lambda: _schedule_coro(broadcast_state()),
    )
    ACTIVE_BODY_TOOLS = body_tools_service

    class AuraHTTPHandler(BodyToolsHTTP, AgentHubHTTP, FaceFollowHTTP, PairedBridgeHTTP, ProposalHTTP, CalendarHTTP, SimpleHTTPRequestHandler):
        calendar_sync = paired_calendar
        proposals = paired_proposals
        paired_bridge = bridge_service
        agent_hub = agent_hub_service
        body_tools = body_tools_service

        def calendar_private(self):
            return bool(state_dict["privacy_shield"])

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(UI_DIR), **kwargs)

        def _send_json(self, obj: dict, status: int = 200):
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            for k, v in (
                ("Content-Type", "application/json; charset=utf-8"),
                ("Access-Control-Allow-Origin", "*"),
                ("Access-Control-Allow-Methods", "GET, POST, OPTIONS"),
                ("Access-Control-Allow-Headers", "Content-Type"),
                ("Content-Length", str(len(raw))),
            ):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def do_OPTIONS(self):
            self._send_json({"ok": True})

        def _read_json_body(self, max_bytes: int = 32768) -> dict:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= max_bytes:
                raise ValueError("invalid content length")
            if size == 0:
                return {}
            return json.loads(self.rfile.read(size).decode("utf-8"))

        def _require_private_client(self) -> bool:
            if is_private_client_ip(self.client_address[0]):
                return True
            self._send_json({"ok": False, "error": "Local network access required"}, 403)
            return False

        def do_POST(self):
            if self._body_tools_post() or self._agent_hub_post() or self._proposal_post() or self._bridge_post() or self.follow_post():
                return
            if self.path == "/api/event":
                if not self._require_private_client():
                    return
                try:
                    ev = self._read_json_body()
                    res = director.handle_event(ev, has_pending_proposal=_has_pending_proposal())
                    is_local_sensor = self.client_address[0] in ("127.0.0.1", "::1")
                    for act in res.get("actions") or []:
                        if act.get("type") == "gesture_proposal_decision":
                            if is_local_sensor:
                                decided = _decide_displayed(act.get("decision"), state_dict.get("approval_id"), approved_by=str(act.get("approved_by") or "gesture_sen0202"))
                                if decided is not None:
                                    _schedule_coro(broadcast_json(decided))
                        else:
                            _execute_hub_action(act)
                    if not res.get("lightweight"):
                        _sync_character_state(res.get("snapshot"))
                        _schedule_coro(broadcast_state())
                    if should_wake_dsh_for_event(ev, res):
                        notify_dsh_wake("sensor_event", source="api_event", payload=ev)
                except Exception as exc:
                    return self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 400)
                return self._send_json({"ok": True, "state": director.state})
            if self.path == "/api/agent/action":
                if not self._require_private_client():
                    return
                try:
                    result = _execute_hub_action(self._read_json_body())
                except Exception as exc:
                    return self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 400)
                return self._send_json(result, 200 if result.get("ok") else 400)
            if self.path == "/api/character/state":
                if not self._require_private_client():
                    return
                try:
                    p = self._read_json_body()
                    snap = director.set_state(str(p.get("state") or "IDLE"), reason=str(p.get("reason") or "http_api"), hold_s=p.get("hold_s"), line=str(p.get("line") or ""))
                except Exception as exc:
                    return self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 400)
                return self._send_json({"ok": True, "character": snap})
            if self.path == "/api/voice/control":
                if not self._require_private_client():
                    return
                try:
                    code, reply = dispatch_voice_http(self._read_json_body(), voice_client=voice_client, director=director, sync_character=_sync_character_state, schedule_broadcast=lambda: _schedule_coro(broadcast_state()))
                except Exception as exc:
                    return self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 400)
                return self._send_json(reply, code)
            if self.path == "/api/servo/manual":
                if not is_same_origin_local_request(self.client_address[0], self.headers.get("Host", ""), self.headers.get("Origin", ""), self.headers.get("Sec-Fetch-Site", "")) or not self.headers.get("Origin", ""):
                    return self._send_json({"ok": False, "error": "Use the RDK page from the same local network"}, 403)
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 1 <= size <= 512 or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                        raise ValueError("Invalid request")
                    self.connection.settimeout(3)
                    raw = self.rfile.read(size)
                    if len(raw) != size:
                        raise ValueError("Incomplete request")
                    code, reply = follow_service.manual(json.loads(raw))
                    _sync_turntable_state()
                except (ValueError, OSError):
                    return self._send_json({"ok": False, "error": "Invalid request"}, 400)
                return self._send_json(reply, code)
            if self.path != "/api/screen-ocr":
                return super().do_POST()
            if self.calendar_sync.cipher is None or not ocr_reviewer.ocr_ready:
                return self._calendar_reply(503)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 36 <= size <= MAX_REQUEST_BYTES or self.headers.get("Content-Type") != "application/octet-stream":
                    raise ValueError("invalid request")
                self.connection.settimeout(8)
                envelope = self.rfile.read(size)
                if len(envelope) != size:
                    raise ValueError("incomplete request")
                reply = screen_ocr_processor.process(envelope, self.calendar_sync.cipher, ocr_reviewer)
            except (ValueError, TimeoutError, OverflowError):
                self._calendar_reply(400)
            except OSError:
                self._calendar_reply(503)
            except Exception as error:
                print(f"Screen OCR failed: {type(error).__name__}", flush=True)
                self._calendar_reply(500)
            else:
                self._calendar_reply(200, reply, "application/octet-stream")

        def do_GET(self):
            if self._body_tools_get() or self._agent_hub_get() or self.follow_get() or self._calendar_get():
                return
            if self.path.startswith("/api/status"):
                expire_kiosk_card(core, state_dict, on_feedback=_record_kiosk_feedback)
                refresh_connected_pc(state_dict, calendar=self.calendar_sync)
                state_dict["soc_temp_c"] = read_soc_temp_c()
                _sync_character_state()
                state_dict["face_follow"] = follow_service.status()
                state_dict["camera_control"] = camera_owner.status()
                safe_state = sanitize_state_for_client(
                    state_dict, is_local_kiosk=(self.client_address[0] == "127.0.0.1")
                )
                self._send_json({"ok": True, "state": safe_state})
                return
            if self.path.startswith("/api/character"):
                return self._send_json({"ok": True, "character": director.snapshot()})
            if self.path.startswith("/api/review"):
                return self._send_json({"ok": True, "review": ocr_reviewer.build_daily_review()})
            if self.path.startswith("/api/observations"):
                return self._send_json({"ok": True, "observations": ocr_reviewer.load_observations(limit=30)})
            if self.path.startswith("/api/capabilities"):
                return self._send_json({"ok": True, "capabilities": hub_capabilities.list_capabilities(), "audit": hub_capabilities.recent_audit(20)})
            super().do_GET()

    AuraHTTPHandler.follow_service = follow_service
    AuraHTTPHandler.camera_owner = camera_owner

    for candidate_port in (port, 18080, 18081):
        try:
            srv = ThreadingHTTPServer(("0.0.0.0", candidate_port), AuraHTTPHandler)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            start_discovery_beacon(http_port=srv.server_port, state_dict=state_dict, calendar_sync=paired_calendar)
            return srv, srv.server_port
        except OSError:
            continue
    raise OSError(f"Unable to bind HTTP UI server on ports {port}/18080/18081")


async def broadcast_json(obj: dict):
    if not CLIENTS:
        return
    payload = json.dumps(obj, ensure_ascii=False)
    await asyncio.gather(*(c.send(payload) for c in list(CLIENTS)), return_exceptions=True)


async def broadcast_state():
    refresh_connected_pc(state_dict, calendar=ACTIVE_CALENDAR)
    state_dict["soc_temp_c"] = read_soc_temp_c()
    state_dict["kill_latched"] = core.kill_latched
    if not CLIENTS:
        return
    await asyncio.gather(
        *(
            c.send(
                json.dumps(
                    sanitize_state_for_client(state_dict, is_local_kiosk=_local_kiosk(c)),
                    ensure_ascii=False,
                )
            )
            for c in list(CLIENTS)
        ),
        return_exceptions=True,
    )


async def ws_handler(websocket):
    remote = getattr(websocket, "remote_address", None)
    if not remote or not is_private_client_ip(remote[0]):
        await websocket.close(code=1008, reason="local network only")
        return
    CLIENTS.add(websocket)
    state_dict["soc_temp_c"] = read_soc_temp_c()
    initial_view = sanitize_state_for_client(state_dict, is_local_kiosk=_local_kiosk(websocket))
    await websocket.send(json.dumps(initial_view, ensure_ascii=False))
    try:
        async for raw in websocket:
            await handle_ws_message(
                websocket,
                json.loads(raw),
                core=core,
                state_dict=state_dict,
                bpu=bpu,
                ocr_reviewer=ocr_reviewer,
                director=director,
                follow_service=follow_service,
                servo_owner=servo_owner,
                camera_owner=camera_owner,
                voice_client=voice_client,
                local_kiosk=_local_kiosk,
                display_proposal=_display_proposal,
                decide_displayed=_decide_displayed,
                apply_turntable=_apply_turntable_action,
                sync_turntable=_sync_turntable_state,
                sync_character=_sync_character_state,
                append_history=append_history,
                append_memory=append_memory,
                broadcast_json=broadcast_json,
                broadcast_state=broadcast_state,
            )
    finally:
        CLIENTS.discard(websocket)


async def telemetry_loop(calendar: CalendarSync):
    tick_count, last_cal_fp = 0, None
    while True:
        await asyncio.sleep(3.0)
        tick_count += 1
        expire_kiosk_card(core, state_dict, on_feedback=_record_kiosk_feedback)
        refresh_connected_pc(state_dict, calendar=calendar)
        camera_owner.tick()
        f_status = follow_service.status()
        state_dict["face_follow"] = f_status
        state_dict["camera_control"] = camera_owner.status()
        if (f_status.get("camera") or {}).get("streaming"):
            state_dict["user_present"] = bool((f_status.get("tracker") or {}).get("state") == "locked")
        else:
            state_dict["user_present"] = None
        cal_events = calendar.status(private=bool(state_dict["privacy_shield"]))["events"]
        cal_fp = tuple((e.get("id"), e.get("date"), e.get("start_time")) for e in cal_events[:20])
        if last_cal_fp is not None and cal_fp != last_cal_fp:
            notify_dsh_wake("calendar_changed", source="telemetry_loop", payload={"count": len(cal_events)})
        last_cal_fp = cal_fp
        vision_sig = await asyncio.to_thread(
            director.observe_vision, f_status, calendar_events=cal_events,
            pc_connected=bool(state_dict.get("connected_pc")), has_desktop_preview=bool(state_dict.get("preview_b64")),
        )
        forward_director_signal(vision_sig, source="vision_loop")
        tick_sig = await asyncio.to_thread(
            director.tick,
            calendar_events=cal_events if tick_count % 5 == 1 and not state_dict["privacy_shield"] else None,
            pc_connected=bool(state_dict.get("connected_pc")),
        )
        forward_director_signal(tick_sig, source="director_tick")
        _sync_character_state()
        await broadcast_state()


async def main():
    global MAIN_LOOP
    MAIN_LOOP = asyncio.get_running_loop()
    ensure_hardware_ready()
    calendar = open_calendar()
    _, bound_http_port = start_http_server(18080, calendar=calendar)
    if camera_owner.policy == "always_on" and os.environ.get("AURA_ENABLE_FACE_FOLLOW", "1") == "1":
        camera_owner.open(actor="boot", reason="常驻摄像头策略启动")
    print(f"AURA-X5 V3 HDMI UI: http://0.0.0.0:{bound_http_port} | WS: ws://0.0.0.0:8765 | BPU={active_model_path} | CAM={camera_owner.policy}")
    print("Character Director active (8 states + voice/gesture/servo hub)", flush=True)
    async with websockets.serve(ws_handler, "0.0.0.0", 8765):
        await telemetry_loop(calendar)


if __name__ == "__main__":
    asyncio.run(main())

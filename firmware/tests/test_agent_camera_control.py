"""Unit tests for Agent-owned CameraController, cap.board.camera, and Orchestrator camera tools."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from firmware.agent_hub import AgentHubService
from firmware.agent_telemetry import AgentEventStream, ModelPoolConfig, WakeupScheduler
from firmware.face_follow.camera_controller import CameraController, POLICY_AGENT_ONLY, POLICY_ALWAYS_ON
from firmware.face_follow.servo_controller import ServoController
from firmware.hub_actions import create_hub_capability_registry, execute_hub_action


class _FakeCamera:
    def __init__(self) -> None:
        self.started = False
        self.jpeg = b"\xff\xd8\xff\xe0FAKEJPEGDATA1234567890"

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.started = False

    def get_jpeg(self) -> bytes:
        return self.jpeg if self.started else b""

    def get_raw_jpeg(self) -> bytes:
        return self.jpeg if self.started else b""

    def status(self) -> dict:
        return {
            "connected": self.started,
            "streaming": self.started,
            "width": 320,
            "height": 240,
            "fps": 5.0 if self.started else 0.0,
        }


class _FakeFollowService:
    def __init__(self, servo: ServoController) -> None:
        self.servo = servo
        self.camera = _FakeCamera()
        self.mode = "idle"
        self.started = False

    def start(self) -> None:
        self.started = True
        self.camera.start()

    def stop(self) -> None:
        self.started = False
        self.camera.stop()

    def set_mode(self, mode: str) -> dict:
        self.mode = mode
        return {"ok": True, "mode": mode}

    def auto_orient(self, include_tilt: bool = True) -> dict:
        return {"ok": True, "rotate": 0, "tilt_deg": 0.0, "include_tilt": include_tilt}

    def status(self) -> dict:
        return {
            "mode": self.mode,
            "camera": self.camera.status(),
            "tracker": {"state": "locked" if self.started else "searching"},
            "servo": self.servo.status(),
        }


class _FakeTurntableStatus:
    connected = True
    interface_available = True
    output_active = True
    backend = "mock"
    feedback_available = False
    command_accepted = True
    error = None


class _FakeTurntable:
    is_connected = True

    def __init__(self) -> None:
        self.last = 90.0

    def set_angle(self, deg: float) -> float:
        self.last = float(deg)
        return self.last

    def stop_output(self) -> None:
        pass

    def status(self):
        return _FakeTurntableStatus()


class _FakeCore:
    kill_latched = False


class _FakeDirector:
    auto_servo_choreography = False
    state = "IDLE"

    def set_state(self, st: str, **_kwargs):
        self.state = st
        return {"state": st}

    def perform_servo_emote(self, _cmd: str, force: bool = False):
        pass


class _FakeCalendar:
    def status(self, private: bool = False):
        return {"configured": False, "online": False, "private": private, "events": []}


class _FakeVoiceClient:
    def post_async(self, *_args, **_kwargs):
        pass

    def post_sync(self, *_args, **_kwargs):
        return {"ok": True}


class AgentCameraControlTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.core = _FakeCore()
        self.state_dict: dict = {"privacy_shield": False, "kill_latched": False, "turntable_angle": 90}
        self.servo = ServoController(_FakeTurntable(), blocked=lambda: self.core.kill_latched)
        self.follow = _FakeFollowService(self.servo)
        self.camera_owner = CameraController(
            self.follow,
            policy=POLICY_AGENT_ONLY,
            blocked=lambda: self.core.kill_latched or bool(self.state_dict.get("privacy_shield")),
        )
        self.cfg = ModelPoolConfig(path=self.tmp_dir / "models.json")
        self.events = AgentEventStream(maxlen=120)
        self.wakeups = WakeupScheduler(store_path=self.tmp_dir / "wakeups.json", event_stream=self.events)
        self.registry = create_hub_capability_registry(
            get_core=lambda: self.core,
            state_dict=self.state_dict,
            director=_FakeDirector(),
            follow_service=self.follow,
            servo_owner=self.servo,
            camera_owner=self.camera_owner,
            voice_client=_FakeVoiceClient(),
            schedule_coro=lambda _c: None,
            broadcast_json=lambda _o: None,
            broadcast_state=lambda: None,
            sync_character=lambda _s=None: None,
            sync_turntable=lambda: None,
            offer_voice_task=lambda _p: None,
            clear_voice_temp_follow=lambda: None,
        )

    def tearDown(self) -> None:
        self.wakeups.stop()
        self._tmp.cleanup()

    def test_default_standby_auto_wake_capture_and_auto_sleep(self) -> None:
        self.assertEqual(self.camera_owner.power_state(), "standby")
        self.assertFalse(self.follow.started)

        cap = self.camera_owner.capture_frame(
            actor="orchestrator",
            reason="确认桌面上有没有水杯",
            auto_wake=True,
            auto_sleep_after=True,
            wait_frame_s=1.0,
        )
        self.assertTrue(cap["ok"])
        self.assertTrue(cap["woke_temporarily"])
        self.assertTrue(cap["slept_after"])
        self.assertEqual(cap["jpeg"], self.follow.camera.jpeg)
        self.assertFalse(self.follow.started)
        self.assertEqual(self.camera_owner.power_state(), "standby")
        self.assertEqual(self.camera_owner.captures, 1)

        actions = [t["action"] for t in self.camera_owner.recent_trace(10)]
        self.assertIn("open", actions)
        self.assertIn("close", actions)
        self.assertIn("capture", actions)

    def test_privacy_shield_blocks_and_forces_immediate_shutdown(self) -> None:
        res = self.camera_owner.set_follow(True, actor="orchestrator", reason="跟随用户")
        self.assertTrue(res["ok"])
        self.assertTrue(self.follow.started)
        self.assertEqual(self.follow.mode, "auto")

        self.state_dict["privacy_shield"] = True
        self.assertTrue(self.camera_owner.enforce_safety(reason="隐私护盾激活"))
        self.assertFalse(self.follow.started)
        self.assertEqual(self.follow.mode, "idle")
        self.assertEqual(self.camera_owner.power_state(), "blocked")

        # Subsequent open and registry action must be rejected cleanly
        blocked_open = self.camera_owner.open(actor="orchestrator", reason="尝试在隐私下开启")
        self.assertFalse(blocked_open["ok"])
        self.assertEqual(blocked_open["error"], "blocked_by_privacy_or_kill")

        reg_res = execute_hub_action({"type": "camera", "op": "open", "reason": "尝试绕过"}, registry=self.registry)
        self.assertFalse(reg_res["ok"])
        self.assertTrue(reg_res.get("blocked"))

    def test_temporary_wake_lease_and_policy_switch(self) -> None:
        self.camera_owner.open(actor="desktop_console", owner="manual", reason="临时预览", duration_s=5.0)
        self.assertTrue(self.follow.started)
        self.assertEqual(self.camera_owner.power_state(), "streaming")

        # Before expiry, stays open
        self.camera_owner.tick(now=time.monotonic() + 1.0)
        self.assertTrue(self.follow.started)

        # After expiry, auto-sleeps
        self.camera_owner.tick(now=time.monotonic() + 10.0)
        self.assertFalse(self.follow.started)
        self.assertEqual(self.camera_owner.power_state(), "standby")

        # Policy switch to always_on wakes camera; back to agent_only sleeps camera
        p1 = self.camera_owner.set_policy(POLICY_ALWAYS_ON, actor="console")
        self.assertTrue(p1["ok"])
        self.assertTrue(self.follow.started)
        p2 = self.camera_owner.set_policy(POLICY_AGENT_ONLY, actor="console")
        self.assertTrue(p2["ok"])
        self.assertFalse(self.follow.started)

    def test_agent_hub_camera_tools_look_scan_and_memory_writeback(self) -> None:
        hub = AgentHubService(
            calendar_sync=_FakeCalendar(),
            state_dict=self.state_dict,
            director=_FakeDirector(),
            follow_service=self.follow,
            servo_owner=self.servo,
            camera_owner=self.camera_owner,
            hub_capabilities=self.registry,
            voice_client=_FakeVoiceClient(),
            schedule_coro=lambda _c: None,
            broadcast_json=lambda _o: None,
            broadcast_state=lambda: None,
            model_config=self.cfg,
            event_stream=self.events,
            wakeup_scheduler=self.wakeups,
        )
        # Stub VLM & memory ingest to test full AgentHubService tool pipeline offline
        hub._analyze_jpeg_with_vlm = lambda _jpeg, q: {"ok": True, "description": f"看到桌面有一杯咖啡（针对：{q}）"}  # type: ignore[method-assign]
        saved_memories = []
        hub.ingest_memory = lambda **kw: (saved_memories.append(kw) or {"ok": True, "memory": {"id": "mem-cam-1"}})  # type: ignore[method-assign]

        # 1) camera_look wakes camera, analyzes, saves memory with thumbnail, and auto-sleeps
        look_res = hub._execute_tool(
            "camera_look",
            {"question": "桌面上有什么", "save_memory": True, "keep_open": False},
        )
        self.assertTrue(look_res["ok"])
        self.assertIn("咖啡", look_res["description"])
        self.assertTrue(look_res["woke_temporarily"])
        self.assertTrue(look_res["slept_after"])
        self.assertTrue(look_res["memory_saved"])
        self.assertTrue(len(look_res["thumbnail_b64"]) > 10)
        self.assertEqual(len(saved_memories), 1)
        self.assertEqual(saved_memories[0]["source_type"], "camera_vision")
        self.assertFalse(self.follow.started)

        # 2) camera_control(start_follow) wakes camera and enables auto follow
        follow_res = hub._execute_tool(
            "camera_control",
            {"action": "start_follow", "reason": "用户说跟着我看"},
        )
        self.assertTrue(follow_res["ok"])
        self.assertTrue(self.follow.started)
        self.assertEqual(self.follow.mode, "auto")

        # 3) camera_control(stop_follow, close_when_idle=True) returns to standby
        stop_res = hub._execute_tool(
            "camera_control",
            {"action": "stop_follow", "close_when_idle": True, "reason": "结束跟随"},
        )
        self.assertTrue(stop_res["ok"])
        self.assertEqual(self.follow.mode, "idle")
        self.assertFalse(self.follow.started)

        # 4) camera_control(scan_scene) coordinates servo & camera then returns to standby
        scan_res = hub._execute_tool(
            "camera_control",
            {"action": "scan_scene", "question": "环视桌面找用户", "reason": "用户让环视一下"},
        )
        self.assertTrue(scan_res["ok"])
        self.assertEqual(len(scan_res["angles_scanned"]), 3)
        self.assertIn("咖啡", scan_res["description"])
        self.assertFalse(self.follow.started)

        # 5) overview & context expose real camera ownership & trace
        ov = hub.overview()
        self.assertEqual(ov["camera"]["policy"], POLICY_AGENT_ONLY)
        self.assertGreater(len(ov["camera"]["trace"]), 0)
        ctx = hub._gather_context("看看前面")
        self.assertEqual(ctx["camera_policy"], POLICY_AGENT_ONLY)
        self.assertEqual(ctx["camera_state"], "standby")
        snap = self.events.active_workers_snapshot()
        self.assertTrue(any(s["id"] == "camera_controller" for s in snap["stations"]))


if __name__ == "__main__":
    unittest.main()

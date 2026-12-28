"""Unit tests for responsive face-follow tuning and directional gesture servo glance-and-return."""

from __future__ import annotations

import os
import sys
import time
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from character_director import CharacterDirector
from face_follow.types import Face
from face_follow.follow_controller import FollowConfig, FollowController
from face_follow.servo_controller import OWNER_AUTO, ServoController
from face_follow.target_tracker import TargetTracker


class _FakeTurntable:
    def __init__(self) -> None:
        self.is_connected = True
        self.angles: list[float] = []
        self._last = 90.0

    def set_angle(self, angle: float) -> float:
        self._last = round(float(angle), 2)
        self.angles.append(self._last)
        return self._last

    def stop_output(self) -> None:
        pass

    def status(self):
        return SimpleNamespace(
            connected=True,
            interface_available=True,
            output_active=True,
            backend="fake",
            feedback_available=False,
            command_accepted=True,
            error=None,
        )


class _DummyVoice:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def post_async(self, path: str, payload: dict) -> None:
        self.calls.append((path, payload))

    def post_sync(self, path: str, payload: dict):
        self.calls.append((path, payload))
        return {"value": 186}

    def get_status(self):
        return None


class GestureServoReactionTests(unittest.TestCase):
    def test_responsive_face_follow_defaults_react_quickly(self) -> None:
        cfg = FollowConfig(enabled=True)
        ctrl = FollowController(cfg)
        tracker = TargetTracker(frame_width=320, frame_height=240)

        # Face appears noticeably to the right (x=220..280 => cx=250, offset=+0.5625)
        face = Face(x=220, y=80, w=60, h=60, score=0.95)
        out1 = tracker.update([face], now=1.0)
        # First frame acquires lock (lock_hits=2), second frame moves immediately with larger step
        self.assertIsNone(ctrl.step(out1, 320, now=1.0))

        out2 = tracker.update([face], now=1.2)
        new_angle = ctrl.step(out2, 320, now=1.2)
        self.assertIsNotNone(new_angle)
        # Expect a decisive step (>= 6 deg, capped at max_step_deg=8.0) instead of sluggish <= 3 deg
        self.assertGreaterEqual(abs(new_angle - 90.0), 6.0)
        self.assertLessEqual(abs(new_angle - 90.0), 8.0)

    def test_swipe_flick_glances_and_returns_under_owner_auto(self) -> None:
        tt = _FakeTurntable()
        servo = ServoController(tt)
        servo.claim(OWNER_AUTO)
        # Simulate user sitting off-center so face-follow parked the servo at 105°
        res = servo.set_angle(105, source=OWNER_AUTO)
        self.assertTrue(res["ok"])
        tt.angles.clear()

        voice = _DummyVoice()
        director = CharacterDirector(servo_owner=servo, voice_client=voice)

        # 1) Swipe left -> should preempt auto, smoothly glide to -28 (77°) in >=25 frames, then return to 105°
        out_left = director.handle_event({"topic": "input.gesture", "kind": "flick_left"})
        self.assertIn({"type": "ui_nav_step", "delta": -1}, out_left["actions"])
        self.assertTrue(servo.is_auto_preempted())

        time.sleep(1.30)
        self.assertEqual(servo.rejected, 0, f"Auto ownership should not reject swipe glance: {servo.last_error}")
        self.assertEqual(servo.owner, OWNER_AUTO, "OWNER_AUTO must be preserved after gesture glance")
        self.assertGreaterEqual(len(tt.angles), 25, f"Expected silky 50Hz multi-frame curve, got {len(tt.angles)} frames")
        self.assertAlmostEqual(min(tt.angles), 77.0, delta=0.5)
        self.assertAlmostEqual(tt.angles[-1], 105.0, delta=0.5)

        # 2) Swipe right -> should smoothly glide to +28 (133°), then return to 105°
        tt.angles.clear()
        out_right = director.handle_event({"topic": "input.gesture", "kind": "flick_right"})
        self.assertIn({"type": "ui_nav_step", "delta": 1}, out_right["actions"])
        self.assertTrue(servo.is_auto_preempted())

        time.sleep(1.30)
        self.assertEqual(servo.rejected, 0)
        self.assertEqual(servo.owner, OWNER_AUTO)
        self.assertAlmostEqual(max(tt.angles), 133.0, delta=0.5)
        self.assertAlmostEqual(tt.angles[-1], 105.0, delta=0.5)

    def test_approach_flick_leave_sequence_does_not_cancel_glance(self) -> None:
        tt = _FakeTurntable()
        servo = ServoController(tt)
        servo.claim(OWNER_AUTO)
        servo.set_angle(90, source=OWNER_AUTO)
        tt.angles.clear()

        director = CharacterDirector(servo_owner=servo, voice_client=_DummyVoice())
        director.handle_event({"topic": "input.gesture", "kind": "approach"})
        director.handle_event({"topic": "input.gesture", "kind": "flick_right"})
        time.sleep(0.06)
        # Real SEN0202 emits `leave` ~60ms after flick as hand exits the field
        director.handle_event({"topic": "input.gesture", "kind": "leave"})
        time.sleep(1.30)

        self.assertEqual(servo.rejected, 0, f"Passive approach/leave must not fight OWNER_AUTO: {servo.last_error}")
        self.assertEqual(servo.owner, OWNER_AUTO)
        self.assertAlmostEqual(max(tt.angles), 118.0, delta=0.5)
        self.assertAlmostEqual(tt.angles[-1], 90.0, delta=0.5)

    def test_edge_exit_chase_follows_head_leaving_narrow_frame(self) -> None:
        cfg = FollowConfig(enabled=True, invert=True)
        ctrl = FollowController(cfg)
        tracker = TargetTracker(frame_width=240, frame_height=320)

        # Face near right edge of 240px frame (cx=195 => offset=+0.625)
        f_edge = Face(x=165, y=100, w=60, h=60, score=0.95)
        tracker.update([f_edge], now=1.0)
        out2 = tracker.update([f_edge], now=1.2)
        a1 = ctrl.step(out2, 240, now=1.2)
        self.assertIsNotNone(a1)
        self.assertLess(a1, 90.0)  # invert=True -> decreases angle toward +offset

        # Face moves completely out of the narrow frame -> controller should chase in same direction!
        out_lost = tracker.update([], now=1.45)
        a_chase = ctrl.step(out_lost, 240, now=1.45)
        self.assertIsNotNone(a_chase)
        self.assertEqual(ctrl.state, "chasing")
        self.assertLess(a_chase, a1)

    def test_rapid_double_swipe_does_not_drift_origin(self) -> None:
        tt = _FakeTurntable()
        servo = ServoController(tt)
        servo.claim(OWNER_AUTO)
        servo.set_angle(105, source=OWNER_AUTO)
        tt.angles.clear()

        director = CharacterDirector(servo_owner=servo, voice_client=_DummyVoice())
        director.handle_event({"topic": "input.gesture", "kind": "flick_left"})
        time.sleep(0.18)  # Mid-animation while servo is away from 105°
        director.handle_event({"topic": "input.gesture", "kind": "flick_left"})
        time.sleep(1.30)

        self.assertEqual(servo.rejected, 0)
        self.assertEqual(servo.owner, OWNER_AUTO)
        self.assertAlmostEqual(tt.angles[-1], 105.0, delta=0.5)

    def test_gesture_approves_and_rejects_pending_proposal_with_servo_feedback(self) -> None:
        tt = _FakeTurntable()
        servo = ServoController(tt)
        servo.claim(OWNER_AUTO)
        servo.set_angle(105, source=OWNER_AUTO)
        tt.angles.clear()

        voice = _DummyVoice()
        director = CharacterDirector(servo_owner=servo, voice_client=voice)

        # 1) flick_right with pending proposal -> approve + silky double-swing nod
        out_approve = director.handle_event(
            {"topic": "input.gesture", "kind": "flick_right"},
            has_pending_proposal=True,
        )
        self.assertIn(
            {"type": "gesture_proposal_decision", "decision": "approve", "approved_by": "gesture_sen0202"},
            out_approve["actions"],
        )
        self.assertTrue(any(p == "/sfx" and payload.get("name") == "happy" for p, payload in voice.calls))
        time.sleep(1.30)
        self.assertEqual(servo.rejected, 0)
        self.assertEqual(servo.owner, OWNER_AUTO)
        self.assertAlmostEqual(max(tt.angles), 121.0, delta=0.5)
        self.assertAlmostEqual(min(tt.angles), 89.0, delta=0.5)
        self.assertAlmostEqual(tt.angles[-1], 105.0, delta=0.5)

        # 2) flick_up with pending proposal -> also approves
        out_up = director.handle_event(
            {"topic": "input.gesture", "kind": "flick_up"},
            has_pending_proposal=True,
        )
        self.assertIn(
            {"type": "gesture_proposal_decision", "decision": "approve", "approved_by": "gesture_sen0202"},
            out_up["actions"],
        )
        time.sleep(1.30)

        # 3) flick_down with pending proposal -> reject + silky left-right head shake
        tt.angles.clear()
        out_reject = director.handle_event(
            {"topic": "input.gesture", "kind": "flick_down"},
            has_pending_proposal=True,
        )
        self.assertIn(
            {"type": "gesture_proposal_decision", "decision": "reject", "approved_by": "gesture_sen0202"},
            out_reject["actions"],
        )
        time.sleep(1.30)
        self.assertEqual(servo.rejected, 0)
        self.assertEqual(servo.owner, OWNER_AUTO)
        self.assertAlmostEqual(min(tt.angles), 85.0, delta=0.5)
        self.assertAlmostEqual(max(tt.angles), 125.0, delta=0.5)
        self.assertAlmostEqual(tt.angles[-1], 105.0, delta=0.5)

    def test_kiosk_decide_displayed_accepts_gesture_sen0202_actor(self) -> None:
        from agent_core import ActionProposal, SafetyGatedAgentCore
        from kiosk_state import build_initial_state, decide_displayed, display_proposal

        servo = ServoController(_FakeTurntable())
        director = CharacterDirector(servo_owner=servo, voice_client=_DummyVoice())
        core = SafetyGatedAgentCore()
        state = build_initial_state(
            active_model_path="test.bin",
            ocr_ready=True,
            servo_owner=servo,
            telemetry_dict={},
            director_snap=director.snapshot(),
        )
        prop = ActionProposal("prop-g1", "明天下午三点评审", "自动写入日历", [], "ev-1")
        display_proposal(core, state, prop, proposal_source="paired_proposal")

        seen: list[tuple[str, str, str]] = []

        class _FakePaired:
            def decide_local(self, decision: str, proposal_id: str, approved_by: str = "touch_7inch"):
                seen.append((decision, proposal_id, approved_by))
                return {"ok": True}

        res = decide_displayed(
            core,
            state,
            "approve",
            state["approval_id"],
            paired_proposals=_FakePaired(),
            approved_by="gesture_sen0202",
        )
        self.assertIsNotNone(res)
        self.assertEqual(res["decision"], "approve")
        self.assertEqual(res["approved_by"], "gesture_sen0202")
        self.assertEqual(seen, [("approve", "prop-g1", "gesture_sen0202")])
        self.assertEqual(state["status_banner"], "APPROVED")

    def test_camera_expand_tilt_preserves_fov_and_zoom_clamps(self) -> None:
        import numpy as np
        from face_follow.camera_manager import CameraManager, transform_image

        cam = CameraManager(zoom=1.0, expand_tilt=True)
        self.assertEqual(cam.zoom, 1.0)
        self.assertTrue(cam.expand_tilt)
        self.assertEqual(cam.set_zoom(3.5), 2.0)
        self.assertEqual(cam.set_zoom(0.5), 1.0)

        img = np.zeros((240, 320, 3), dtype=np.uint8)
        expanded = transform_image(img, tilt_deg=20.0, expand_tilt=True)
        self.assertGreater(expanded.shape[1], 320)
        self.assertGreater(expanded.shape[0], 240)

    def test_silky_50hz_emotes_have_no_coarse_stair_jumps(self) -> None:
        tt = _FakeTurntable()
        servo = ServoController(tt)
        servo.claim(OWNER_AUTO)
        servo.set_angle(90, source=OWNER_AUTO)
        director = CharacterDirector(servo_owner=servo, voice_client=_DummyVoice())

        for emote in ("nod", "stretch", "peek", "shake", "greet"):
            tt.angles.clear()
            ok = director.perform_servo_emote(emote, force=True)
            self.assertTrue(ok, f"emote {emote} should be supported")
            time.sleep(0.35)
            self.assertGreaterEqual(len(tt.angles), 8, f"emote {emote} must emit smooth 50Hz sub-steps")
            diffs = [abs(b - a) for a, b in zip(tt.angles, tt.angles[1:])]
            self.assertLessEqual(max(diffs), 3.0, f"emote {emote} had coarse jump: {max(diffs)}")
        self.assertEqual(servo.rejected, 0)

    def test_auto_idle_pwm_detach_and_no_trace_storm(self) -> None:
        stopped_count = 0

        class _CountingTurntable(_FakeTurntable):
            def stop_output(self) -> None:
                nonlocal stopped_count
                stopped_count += 1

        tt = _CountingTurntable()
        traces: list[dict] = []
        motions: list[tuple[bool, float]] = []
        servo = ServoController(
            tt,
            idle_detach_s=0.12,
            on_trace=traces.append,
            on_motion_change=lambda m, d: motions.append((m, d)),
        )
        try:
            director = CharacterDirector(servo_owner=servo, voice_client=_DummyVoice())
            director.handle_event({"topic": "input.gesture", "kind": "flick_left"})
            time.sleep(1.35)

            # 1) All ~40+ 50Hz frames executed smoothly, yet trace callback was NOT spammed 40+ times!
            self.assertGreaterEqual(len(tt.angles), 25)
            self.assertLessEqual(len(traces), 4, f"Expected coalesced start/done trace, got {len(traces)}")
            # 2) Hardware PWM automatically detached after idle_detach_s to silence electrical buzz
            self.assertFalse(servo.output_active, "PWM should auto-detach after motion settles")
            self.assertGreaterEqual(stopped_count, 1)
            self.assertGreaterEqual(servo.auto_detach_count, 1)
            # 3) Motion callback reported start (True) and completion (False)
            self.assertTrue(any(m is True for m, _ in motions))
            self.assertEqual(motions[-1][0], False)
        finally:
            servo.close()

    def test_glide_to_eliminates_coarse_jumps_and_auto_detaches(self) -> None:
        stopped = []

        class _TrackStopTurntable(_FakeTurntable):
            def stop_output(self) -> None:
                stopped.append(time.monotonic())

        tt = _TrackStopTurntable()
        servo = ServoController(tt, idle_detach_s=0.12)
        try:
            res = servo.glide_to(115.0, source=OWNER_AUTO, max_speed_deg_s=60.0, reason="face_follow")
            self.assertTrue(res["ok"])
            time.sleep(0.85)
            self.assertAlmostEqual(servo.angle, 115.0, delta=0.25)
            self.assertGreaterEqual(len(tt.angles), 12)
            diffs = [abs(b - a) for a, b in zip(tt.angles, tt.angles[1:])]
            self.assertLessEqual(max(diffs), 2.5, f"glide_to had coarse jump: {max(diffs)}")
            self.assertFalse(servo.output_active)
            self.assertGreaterEqual(len(stopped), 1)
        finally:
            servo.close()

    def test_dc_blocker_attenuates_50hz_pwm_hum_while_preserving_speech(self) -> None:
        import math
        voice_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "services", "voice"))
        if voice_dir not in sys.path:
            sys.path.insert(0, voice_dir)
        from capture import DCBlocker

        sr = 16000
        # 50Hz electrical hum (0.5s) -> should be attenuated by >18dB (amplitude ratio < 0.12)
        hum = [math.sin(2.0 * math.pi * 50.0 * i / sr) for i in range(sr // 2)]
        f_hum = DCBlocker()
        out_hum, _ = f_hum.process(hum)
        # Measure steady-state second half
        hum_in_rms = math.sqrt(sum(x * x for x in hum[sr // 4:]) / (sr // 4))
        hum_out_rms = math.sqrt(sum(x * x for x in out_hum[sr // 4:]) / (sr // 4))
        self.assertLess(hum_out_rms / hum_in_rms, 0.12, f"50Hz hum not sufficiently attenuated: {hum_out_rms/hum_in_rms:.3f}")

        # 800Hz speech tone -> should pass nearly untouched (> 0.95)
        voice = [math.sin(2.0 * math.pi * 800.0 * i / sr) for i in range(sr // 2)]
        f_voice = DCBlocker()
        out_voice, _ = f_voice.process(voice)
        v_in_rms = math.sqrt(sum(x * x for x in voice[sr // 4:]) / (sr // 4))
        v_out_rms = math.sqrt(sum(x * x for x in out_voice[sr // 4:]) / (sr // 4))
        self.assertGreater(v_out_rms / v_in_rms, 0.95, f"800Hz speech attenuated too much: {v_out_rms/v_in_rms:.3f}")


if __name__ == "__main__":
    unittest.main()

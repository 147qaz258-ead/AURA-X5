"""Unified 8-state Character Director & Hardware Choreographer for AURA-X5.

Bridges voice, SEN0202 3D gestures, 7-inch touch interactions, proactive agent events,
and the physical PWM turntable servo into one coherent living desktop companion.

Canonical character states:
    IDLE | LISTENING | THINKING | SPEAKING | HAPPY | SURPRISED | INTERACTING | SLEEPING
"""
from __future__ import annotations

import datetime
import json
import math
import os
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional

def upcoming_events(events, now, within_minutes):
    """Return local occurrences, including those just across midnight."""
    upcoming = []
    for event in events or ():
        if not event.get("start_time") or not event.get("title"):
            continue
        try:
            start = datetime.datetime.fromisoformat(f"{event['date']}T{event['start_time']}")
        except (KeyError, ValueError):
            continue
        if start.tzinfo is not None:
            continue
        minutes = (start - now).total_seconds() / 60
        if 0 <= minutes <= within_minutes:
            upcoming.append((minutes, event))
    return sorted(upcoming, key=lambda pair: pair[0])


CHARACTER_STATES = (
    "IDLE",
    "LISTENING",
    "THINKING",
    "SPEAKING",
    "HAPPY",
    "SURPRISED",
    "INTERACTING",
    "SLEEPING",
)

STATE_LABELS_ZH = {
    "IDLE": "待机陪伴",
    "LISTENING": "正在倾听",
    "THINKING": "正在思考",
    "SPEAKING": "正在讲话",
    "HAPPY": "开心互动",
    "SURPRISED": "发现新动态",
    "INTERACTING": "手势互动中",
    "SLEEPING": "轻度休眠",
}

STATE_TO_PET_MOOD = {
    "IDLE": "idle",
    "LISTENING": "listening",
    "THINKING": "thinking",
    "SPEAKING": "speaking",
    "HAPPY": "happy",
    "SURPRISED": "surprised",
    "INTERACTING": "interacting",
    "SLEEPING": "sleep",
}

GESTURE_LABELS_ZH = {
    "approach": "手掌接近 · 已唤醒",
    "leave": "手掌离开",
    "flick_left": "向左挥手 · 向左切换",
    "flick_right": "向右挥手 · 向右切换",
    "flick_up": "向上挥手 · 唤醒倾听",
    "flick_down": "向下挥手 · 停止/回主页",
    "airwheel_cw": "顺时针旋转 · 调大音量",
    "airwheel_ccw": "逆时针旋转 · 调小音量",
    "circle_cw": "顺时针画圈 · 调大音量",
    "circle_ccw": "逆时针画圈 · 调小音量",
    "touch_center": "轻触中心 · 抚摸互动",
    "touch_north": "轻触上方 · 打开日历",
    "touch_south": "轻触下方 · 回到首页",
    "touch_east": "轻触右侧 · 看右边",
    "touch_west": "轻触左侧 · 看左边",
}

VOICE_API_URL = os.environ.get("AURA_VOICE_API_URL", "http://127.0.0.1:18081")


class VoiceControlClient:
    """Non-blocking HTTP client talking to `aura-voice.service` control port."""

    def __init__(self, base_url: str = VOICE_API_URL):
        self.base_url = base_url.rstrip("/")

    def _post(self, path: str, payload: Dict[str, Any], timeout: float = 1.5) -> Optional[Dict[str, Any]]:
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                f"{self.base_url}{path}",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None

    def get_status(self) -> Optional[Dict[str, Any]]:
        try:
            req = urllib.request.Request(f"{self.base_url}/status", method="GET")
            with urllib.request.urlopen(req, timeout=0.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("voice") if isinstance(data, dict) else None
        except Exception:
            return None

    def post_async(self, path: str, payload: Dict[str, Any]) -> None:
        threading.Thread(target=self._post, args=(path, payload), daemon=True).start()

    def post_sync(self, path: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return self._post(path, payload)


class CharacterDirector:
    """Single source of truth for the living character state, servo choreography & gesture mapping."""

    def __init__(
        self,
        servo_owner: Any = None,
        voice_client: Optional[VoiceControlClient] = None,
        on_change: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_ui_effect: Optional[Callable[[Dict[str, Any]], None]] = None,
    ):
        self._lock = threading.RLock()
        self.servo = servo_owner
        self.voice = voice_client or VoiceControlClient()
        if self.servo is not None and hasattr(self.servo, "set_motion_callback"):
            # Only bind default motion->voice VAD blanking if no custom callback is installed (e.g. unit test spy).
            if getattr(self.servo, "_on_motion_change", None) is None:
                self.servo.set_motion_callback(
                    lambda moving, dur: self.voice.post_async(
                        "/servo_motion", {"moving": moving, "duration_s": round(dur, 2)}
                    )
                )
        self.on_change = on_change
        self.on_ui_effect = on_ui_effect

        self.state: str = "IDLE"
        self.prev_state: str = "IDLE"
        self.state_since: float = time.monotonic()
        self.revert_at: Optional[float] = None
        self.last_interaction_ts: float = time.monotonic()
        self.sleep_timeout_s: float = 900.0  # 15 min idle -> gentle sleep
        # Default False so hardcoded state transitions do not fight autonomous agent servo tool calls.
        self.auto_servo_choreography: bool = False

        self.voice_info: Dict[str, Any] = {
            "online": False,
            "state": "IDLE",
            "muted": False,
            "volume": 186,
            "profile": "deepseek_chan",
            "energy": 0.0,
            "energy_mode": "idle",
            "last_user_text": "",
            "last_assistant_text": "",
            "last_backend": "",
            "barge_in_count": 0,
        }
        self.gesture_info: Dict[str, Any] = {
            "online": False,
            "hand_present": False,
            "last_kind": "",
            "last_label": "",
            "last_ts": 0.0,
            "nonce": 0,
            "gaze": {"x": 0.5, "y": 0.5, "z": 0.0, "active": False},
            "warning": "",
        }
        self.recent_events: List[Dict[str, Any]] = []
        self._reminded_events: set[tuple] = set()
        self._servo_anim_seq = 0
        self._last_servo_ts = 0.0
        self._servo_priority_until: float = 0.0
        self._glance_origin: Optional[int] = None
        self._glance_origin_until: float = 0.0
        self._last_gesture_sfx_ts = 0.0
        self._work_active_since: Optional[float] = None
        self._last_break_remind_ts: float = 0.0
        # Edge YuNet vision presence state (for proactive greeting, desktop wake & eye-care)
        self._vision_user_present: Optional[bool] = None
        self._vision_absent_since: Optional[float] = None
        self._vision_too_close_since: Optional[float] = None
        self._last_greet_ts: float = 0.0
        self._last_eyecare_ts: float = 0.0
        # BPU pose posture state (slouch alert with 15-min dedup, wave detection)
        self._last_posture_ts: float = 0.0
        self._posture_hold_since: Optional[float] = None
        self._last_wave_emote_ts: float = 0.0
        self._last_voice_probe_ts: float = 0.0
        self.voice_probe_interval_s: float = 15.0

    def _play_gesture_sfx(self, name: str, cooldown_s: float = 2.0) -> None:
        now = time.monotonic()
        with self._lock:
            if (now - self._last_gesture_sfx_ts) < cooldown_s:
                return
            self._last_gesture_sfx_ts = now
        self.voice.post_async("/sfx", {"name": name})

    # ------------------------------------------------------------------ state machine
    def set_state(
        self,
        new_state: str,
        *,
        reason: str = "",
        hold_s: Optional[float] = None,
        choreograph: bool = True,
        line: str = "",
    ) -> Dict[str, Any]:
        norm = str(new_state or "IDLE").upper()
        if norm not in CHARACTER_STATES:
            norm = "IDLE"

        with self._lock:
            changed = norm != self.state
            self.prev_state = self.state
            self.state = norm
            now = time.monotonic()
            if changed:
                self.state_since = now
            if norm != "SLEEPING":
                self.last_interaction_ts = now
            self.revert_at = (now + hold_s) if (hold_s and norm not in ("IDLE", "SLEEPING")) else None

        if choreograph and changed and self.auto_servo_choreography:
            self._choreograph_servo(norm)

        if line and self.on_ui_effect:
            self.on_ui_effect({"type": "character_line", "state": norm, "line": line})

        snap = self.snapshot()
        if self.on_change:
            self.on_change(snap)
        return snap

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "state": self.state,
                "label": STATE_LABELS_ZH.get(self.state, "待机陪伴"),
                "pet_mood": STATE_TO_PET_MOOD.get(self.state, "idle"),
                "prev_state": self.prev_state,
                "voice": dict(self.voice_info),
                "gesture": {
                    **self.gesture_info,
                    "gaze": dict(self.gesture_info["gaze"]),
                },
                "recent_events": list(self.recent_events[:12]),
            }

    def _record_event(self, kind: str, summary: str) -> None:
        with self._lock:
            self.recent_events.insert(0, {"time": time.strftime("%H:%M:%S"), "kind": kind, "summary": summary})
            self.recent_events = self.recent_events[:20]

    # ------------------------------------------------------------------ servo choreography
    def _servo_move(self, angle: float, *, force: bool = False, reason: str = "director_choreo") -> None:
        if self.servo is None or not getattr(self.servo, "available", False):
            return
        try:
            clamped = round(max(35.0, min(145.0, float(angle))), 2)
            try:
                self.servo.set_angle(clamped, source="agent", force=force, reason=reason, actor="character_director")
            except TypeError:
                self.servo.set_angle(clamped, source="agent", force=force)
            self._last_servo_ts = time.monotonic()
        except Exception:
            pass

    def _run_servo_sequence(
        self,
        steps: List[tuple[float, float]],
        *,
        force: bool = False,
        reason: str = "director_choreo",
    ) -> None:
        if self.servo is None or not getattr(self.servo, "available", False) or not steps:
            return
        now = time.monotonic()
        total_dur = sum(max(0.0, float(d)) for _, d in steps) + 0.22
        with self._lock:
            # Never let passive state-change choreography cancel an active forced gesture animation
            # or fight with OWNER_AUTO face-follow.
            if not force:
                if now < self._servo_priority_until:
                    return
                if getattr(self.servo, "owner", None) == "auto":
                    return
            else:
                self._servo_priority_until = max(self._servo_priority_until, now + total_dur)
            self._servo_anim_seq += 1
            my_seq = self._servo_anim_seq

        # Preferred path: delegate to ServoController's single lock-step 50Hz monotonic runner
        # (eliminates competing threads, SD-card trace stalls, and premature preemption expiry).
        if hasattr(self.servo, "run_trajectory"):
            self.servo.run_trajectory(
                steps,
                source="agent",
                force=force,
                reason=reason,
                actor="character_director",
            )
            return

        if force and hasattr(self.servo, "preempt_auto"):
            self.servo.preempt_auto(total_dur)

        def _worker() -> None:
            deadline = time.monotonic()
            for angle, delay in steps:
                with self._lock:
                    if my_seq != self._servo_anim_seq:
                        return
                self._servo_move(angle, force=force, reason=reason)
                if delay > 0:
                    deadline += float(delay)
                    rem = deadline - time.monotonic()
                    if rem > 0:
                        time.sleep(rem)

        threading.Thread(target=_worker, name="servo-choreo", daemon=True).start()

    def _run_smooth_absolute_segments(
        self,
        segments: List[tuple[float, float, float]],
        *,
        force: bool = False,
        dt: float = 0.02,
        reason: str = "director_choreo",
    ) -> None:
        """Execute 50Hz cosine ease-in-out S-curve segments `(target_deg, move_s, dwell_s)` from current angle."""
        if self.servo is None or not getattr(self.servo, "available", False) or not segments:
            return
        cur = max(35.0, min(145.0, float(getattr(self.servo, "angle", 90.0))))
        steps: List[tuple[float, float]] = []
        frame_dt = max(0.015, float(dt))
        for target_deg, move_s, dwell_s in segments:
            target = max(35.0, min(145.0, float(target_deg)))
            n_frames = max(1, int(round(max(0.04, float(move_s)) / frame_dt)))
            if abs(target - cur) < 0.35:
                if dwell_s > 0:
                    steps.append((round(target, 2), float(dwell_s)))
                cur = target
                continue
            for i in range(1, n_frames + 1):
                u = i / n_frames
                ease = 0.5 * (1.0 - math.cos(math.pi * u))
                ang = round(cur + (target - cur) * ease, 2)
                is_last = i == n_frames
                delay = (float(dwell_s) if is_last else frame_dt)
                steps.append((ang, delay))
            cur = target
        if steps:
            self._run_servo_sequence(steps, force=force, reason=reason)

    def _run_smooth_relative_segments(
        self,
        segments: List[tuple[float, float, float]],
        *,
        force: bool = True,
        dt: float = 0.02,
        reason: str = "director_choreo",
    ) -> None:
        """Execute 50Hz cosine ease-in-out S-curve segments `(delta_deg, move_s, dwell_s)` relative to origin.

        Continuous 20ms sub-degree updates match the 50Hz servo PWM frame period, eliminating
        stair-step jerks and drastically lowering start/stop motor current spikes.
        """
        if self.servo is None or not getattr(self.servo, "available", False) or not segments:
            return
        now = time.monotonic()
        total_dur = sum(max(0.0, float(m)) + max(0.0, float(w)) for _, m, w in segments)
        with self._lock:
            if self._glance_origin is not None and now < self._glance_origin_until:
                origin = float(self._glance_origin)
            else:
                origin = max(35.0, min(145.0, float(getattr(self.servo, "angle", 90.0))))
                self._glance_origin = round(origin, 2)
            self._glance_origin_until = now + total_dur + 0.25

        cur = max(35.0, min(145.0, float(getattr(self.servo, "angle", origin))))
        steps: List[tuple[float, float]] = []
        frame_dt = max(0.015, float(dt))
        for delta_deg, move_s, dwell_s in segments:
            target = max(35.0, min(145.0, origin + float(delta_deg)))
            n_frames = max(1, int(round(max(0.04, float(move_s)) / frame_dt)))
            for i in range(1, n_frames + 1):
                u = i / n_frames
                ease = 0.5 * (1.0 - math.cos(math.pi * u))
                ang = round(cur + (target - cur) * ease, 2)
                is_last = i == n_frames
                delay = (float(dwell_s) if is_last else frame_dt)
                steps.append((ang, delay))
            cur = target
        self._run_servo_sequence(steps, force=force, reason=reason)

    def _run_relative_glance(self, delta_deg: int, *, hold_s: float = 0.16) -> None:
        """Silky 50Hz cosine-eased glance toward `delta_deg` and smooth return to origin."""
        self._run_smooth_relative_segments(
            [
                (float(delta_deg), 0.42, float(hold_s)),
                (0.0, 0.46, 0.0),
            ],
            reason=f"gesture_glance({delta_deg:+d}°)",
        )

    def _run_relative_nod_happy(self) -> None:
        """Silky 50Hz happy double-swing approval confirmation around the current servo angle."""
        self._run_smooth_relative_segments(
            [
                (+16.0, 0.26, 0.02),
                (-16.0, 0.32, 0.02),
                (+10.0, 0.24, 0.02),
                (0.0, 0.24, 0.0),
            ],
            reason="gesture_nod_happy",
        )

    def _run_relative_shake(self) -> None:
        """Silky 50Hz left-right head shake for rejecting/deferring a proposal."""
        self._run_smooth_relative_segments(
            [
                (-20.0, 0.26, 0.02),
                (+20.0, 0.34, 0.02),
                (-12.0, 0.26, 0.02),
                (0.0, 0.24, 0.0),
            ],
            reason="gesture_shake",
        )

    def _choreograph_servo(self, state: str) -> None:
        """Passive state transitions using silky 50Hz cosine S-curves (never fights face-follow)."""
        if state == "LISTENING":
            self._run_smooth_absolute_segments([(90.0, 0.48, 0.0)], force=False)
        elif state == "THINKING":
            self._run_smooth_absolute_segments([(78.0, 0.58, 0.0)], force=False)
        elif state == "SPEAKING":
            self._run_smooth_relative_segments(
                [(+8.0, 0.52, 0.04), (-8.0, 0.66, 0.04), (0.0, 0.48, 0.0)],
                force=False,
            )
        elif state == "HAPPY":
            self._run_smooth_relative_segments(
                [(-14.0, 0.32, 0.02), (+16.0, 0.40, 0.02), (-10.0, 0.32, 0.02), (0.0, 0.28, 0.0)],
                force=False,
            )
        elif state == "SURPRISED":
            self._run_smooth_relative_segments(
                [(+15.0, 0.30, 0.16), (0.0, 0.48, 0.0)],
                force=False,
            )
        elif state == "INTERACTING":
            self._run_smooth_absolute_segments([(90.0, 0.42, 0.0)], force=False)
        elif state == "SLEEPING":
            self._run_smooth_absolute_segments([(138.0, 1.05, 0.0)], force=False)
        elif state == "IDLE":
            self._run_smooth_absolute_segments([(90.0, 0.58, 0.0)], force=False)

    def perform_servo_emote(self, emote: str, *, force: bool = False) -> bool:
        """Execute a named 50Hz silky cosine-eased embodied servo emote safely through ServoController."""
        name = str(emote or "center").strip().lower()
        # Relative emotes stay naturally centered around wherever the companion is currently looking.
        relative_emotes: Dict[str, List[tuple[float, float, float]]] = {
            "nod": [(+12.0, 0.24, 0.02), (-10.0, 0.28, 0.02), (+7.0, 0.22, 0.02), (0.0, 0.22, 0.0)],
            "happy": [(-16.0, 0.30, 0.02), (+18.0, 0.38, 0.02), (-14.0, 0.34, 0.02), (+10.0, 0.28, 0.02), (0.0, 0.26, 0.0)],
            "dance": [(-24.0, 0.40, 0.02), (+26.0, 0.54, 0.02), (-22.0, 0.46, 0.02), (+20.0, 0.42, 0.02), (-12.0, 0.32, 0.02), (+8.0, 0.26, 0.02), (0.0, 0.28, 0.0)],
            "stretch": [(-30.0, 0.95, 0.60), (+30.0, 1.35, 0.60), (-14.0, 0.72, 0.20), (0.0, 0.62, 0.0)],
            "neck_care": [(-30.0, 0.95, 0.60), (+30.0, 1.35, 0.60), (-14.0, 0.72, 0.20), (0.0, 0.62, 0.0)],
            "curious": [(-18.0, 0.52, 0.55), (0.0, 0.54, 0.0)],
            "think": [(-15.0, 0.56, 0.18), (-9.0, 0.44, 0.14), (-16.0, 0.44, 0.28), (0.0, 0.54, 0.0)],
            "greet": [(-14.0, 0.30, 0.02), (+16.0, 0.38, 0.02), (-10.0, 0.30, 0.02), (0.0, 0.28, 0.0)],
            "wave": [(-14.0, 0.30, 0.02), (+16.0, 0.38, 0.02), (-10.0, 0.30, 0.02), (0.0, 0.28, 0.0)],
            "peek": [(+24.0, 0.62, 0.42), (+16.0, 0.26, 0.10), (+24.0, 0.28, 0.28), (0.0, 0.46, 0.0)],
            "breathe": [(-10.0, 1.10, 0.20), (+10.0, 1.35, 0.20), (-8.0, 1.10, 0.15), (0.0, 0.85, 0.0)],
            "shake": [(-18.0, 0.34, 0.02), (+18.0, 0.46, 0.02), (-12.0, 0.36, 0.02), (0.0, 0.28, 0.0)],
            "no": [(-18.0, 0.34, 0.02), (+18.0, 0.46, 0.02), (-12.0, 0.36, 0.02), (0.0, 0.28, 0.0)],
            "celebrate": [(-20.0, 0.34, 0.02), (+22.0, 0.48, 0.02), (-16.0, 0.42, 0.02), (+16.0, 0.42, 0.02), (-10.0, 0.32, 0.02), (0.0, 0.28, 0.0)],
            "glance_left": [(-22.0, 0.42, 0.24), (0.0, 0.46, 0.0)],
            "glance_right": [(+22.0, 0.42, 0.24), (0.0, 0.46, 0.0)],
        }
        absolute_emotes: Dict[str, List[tuple[float, float, float]]] = {
            "scan": [(50.0, 0.85, 0.30), (130.0, 1.35, 0.30), (90.0, 0.80, 0.0)],
            "shy": [(136.0, 0.82, 0.60), (120.0, 0.48, 0.35), (136.0, 0.48, 0.0)],
            "privacy": [(138.0, 0.95, 0.0)],
            "sleep": [(138.0, 1.00, 0.0)],
            "left": [(122.0, 0.56, 0.0)],
            "right": [(58.0, 0.56, 0.0)],
            "center": [(90.0, 0.56, 0.0)],
        }
        if name in relative_emotes:
            self._run_smooth_relative_segments(relative_emotes[name], force=force, reason=f"emote:{name}")
            return True
        if name in absolute_emotes:
            self._run_smooth_absolute_segments(absolute_emotes[name], force=force, reason=f"emote:{name}")
            return True
        return False

    def observe_vision(
        self,
        follow_status: Dict[str, Any],
        *,
        calendar_events: Optional[List[Dict[str, Any]]] = None,
        pc_connected: bool = False,
        has_desktop_preview: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """Edge-AI presence observer driven by on-board YuNet face tracker (no cloud calls).

        Returns an optional proactive directive dict when user returns to desk (proactive
        greeting + smart desktop screen switch) or leans too close to the screen (eye-care).
        """
        cam = (follow_status or {}).get("camera") or {}
        if not cam.get("streaming"):
            return None
        tr = (follow_status or {}).get("tracker") or {}
        width = float(cam.get("width") or 240)
        locked = tr.get("state") == "locked" and not follow_status.get("target_lost", True)
        hits = int(tr.get("hits") or 0)
        now = time.monotonic()

        if locked:
            was_absent_s = (now - self._vision_absent_since) if self._vision_absent_since is not None else 0.0
            self._vision_absent_since = None
            prev_present = self._vision_user_present
            self._vision_user_present = True

            # 1) Objective presence transition signal (no hardcoded greeting/room switch — central agent decides)
            waking_from_sleep = self.state == "SLEEPING"
            returning_after_break = (prev_present is False and was_absent_s >= 20.0)
            if hits >= 4 and (waking_from_sleep or returning_after_break) and (now - self._last_greet_ts) >= 180.0:
                self._last_greet_ts = now
                upcoming = upcoming_events(calendar_events, datetime.datetime.now(), 180)
                if waking_from_sleep:
                    self.set_state("IDLE", reason="vision_presence_wake", choreograph=False)
                return {
                    "type": "sensor_signal",
                    "signal": "user_arrived",
                    "facts": {
                        "was_absent_s": round(was_absent_s, 1),
                        "upcoming_count": len(upcoming),
                        "pc_connected": bool(pc_connected),
                        "has_desktop_preview": bool(has_desktop_preview),
                    },
                }

            # 2) Objective close-range distance signal (no hardcoded canned line)
            face_w = float(tr.get("w") or 0.0)
            ratio = face_w / width if width > 0 else 0.0
            if ratio >= 0.62:
                if self._vision_too_close_since is None:
                    self._vision_too_close_since = now
                elif (now - self._vision_too_close_since) >= 12.0 and (now - self._last_eyecare_ts) >= 900.0:
                    self._last_eyecare_ts = now
                    self._vision_too_close_since = None
                    return {
                        "type": "sensor_signal",
                        "signal": "close_viewing_distance",
                        "facts": {"face_width_ratio": round(ratio, 3)},
                    }
            else:
                self._vision_too_close_since = None
        else:
            self._vision_too_close_since = None
            if self._vision_absent_since is None:
                self._vision_absent_since = now
            if (now - self._vision_absent_since) >= 5.0:
                self._vision_user_present = False
            # Quiet auto-sleep after 5 minutes away from desk
            if self.state == "IDLE" and (now - self._vision_absent_since) >= 300.0:
                self.set_state("SLEEPING", reason="vision_absent_sleep")

        # 3) BPU YOLO11-Pose objective posture/wave signals (no hardcoded canned lines)
        pose = (follow_status or {}).get("pose") or {}
        obs = pose.get("observation") or {}
        if pose.get("available") and obs:
            if obs.get("slouching"):
                if self._posture_hold_since is None:
                    self._posture_hold_since = now
                elif (now - self._posture_hold_since) >= 30.0 and (now - self._last_posture_ts) >= 900.0:
                    self._last_posture_ts = now
                    self._posture_hold_since = None
                    return {
                        "type": "sensor_signal",
                        "signal": "posture_slouch",
                        "facts": {"slouching": True},
                    }
            else:
                self._posture_hold_since = None

            if obs.get("waving") and (now - self._last_wave_emote_ts) >= 120.0:
                self._last_wave_emote_ts = now
                self._record_event("vision", "pose_wave")
                return {
                    "type": "sensor_signal",
                    "signal": "user_waved",
                    "facts": {"waving": True},
                }
        return None

    # ------------------------------------------------------------------ unified event ingestion
    def handle_event(self, event: Dict[str, Any], *, has_pending_proposal: bool = False) -> Dict[str, Any]:
        """Ingest any event from voice, gesture, touch or agent subsystems."""
        topic = str(event.get("topic") or "")
        actions: List[Dict[str, Any]] = []

        if __package__:
            from .runtime_samples import observe
        else:
            from runtime_samples import observe
        observe(event)

        if topic == "voice.ready":
            with self._lock:
                self.voice_info["online"] = True
                self.voice_info["profile"] = event.get("tts_profile", self.voice_info["profile"])
                mixer = event.get("mixer") or {}
                if isinstance(mixer, dict) and "HPL" in mixer:
                    self.voice_info["volume"] = int(mixer["HPL"].get("value", self.voice_info["volume"]))
            self._record_event("voice", "语音引擎已就绪")

        elif topic == "voice.state":
            vstate = str(event.get("state") or "IDLE").upper()
            with self._lock:
                self.voice_info["online"] = True
                self.voice_info["state"] = vstate
                if vstate != "SPEAKING" and vstate != "LISTENING":
                    self.voice_info["energy"] = 0.0
            if vstate == "LISTENING":
                # Keep IDLE during passive background listening unless user started speaking or woke us.
                if event.get("hot") or self.state in ("SLEEPING", "INTERACTING"):
                    self.set_state("LISTENING", reason="voice_hot_listen")
            elif vstate == "THINKING":
                self.set_state("THINKING", reason="voice_thinking")
            elif vstate == "SPEAKING":
                self.set_state("SPEAKING", reason="voice_speaking")
            elif vstate == "IDLE":
                if self.state in ("LISTENING", "THINKING", "SPEAKING"):
                    self.set_state("IDLE", reason="voice_idle")

        elif topic == "voice.speech_start":
            with self._lock:
                self.voice_info["online"] = True
            self.set_state("LISTENING", reason="user_speech_start", line="我在听呢…")

        elif topic == "voice.energy":
            with self._lock:
                self.voice_info["online"] = True
                self.voice_info["energy"] = float(event.get("energy", 0.0))
                self.voice_info["energy_mode"] = str(event.get("mode", "idle"))
            # Lightweight energy broadcast without touching servo or state history.
            if self.on_ui_effect:
                self.on_ui_effect({
                    "type": "voice_energy",
                    "energy": self.voice_info["energy"],
                    "mode": self.voice_info["energy_mode"],
                    "state": self.state,
                })
            return {"actions": actions, "snapshot": self.snapshot(), "lightweight": True}

        elif topic == "voice.transcript":
            txt = str(event.get("text") or "").strip()
            if txt:
                with self._lock:
                    self.voice_info["last_user_text"] = txt
                self._record_event("voice.user", txt)
                self.set_state("THINKING", reason="asr_done", line=f"听到了：“{txt[:22]}”")

        elif topic == "voice.reply":
            txt = str(event.get("text") or "").strip()
            emo = str(event.get("emotion") or "NORMAL").upper()
            with self._lock:
                self.voice_info["last_assistant_text"] = txt
                self.voice_info["last_backend"] = str(event.get("backend") or "")
            if txt:
                self._record_event("voice.reply", txt)
            if emo in ("HAPPY", "SURPRISED"):
                self.set_state(emo, reason="reply_emotion", hold_s=3.5, line=txt)
            elif emo == "SLEEPING":
                self.set_state("SLEEPING", reason="reply_sleep", line=txt)

        elif topic == "voice.barge_in":
            with self._lock:
                self.voice_info["barge_in_count"] += 1
            self._record_event("voice", "用户打断播报")
            self.set_state("LISTENING", reason="barge_in", line="嗯？你说，我在听。")

        elif topic == "voice.volume":
            val = int(event.get("value", self.voice_info["volume"]))
            with self._lock:
                self.voice_info["volume"] = val
            if self.on_ui_effect:
                self.on_ui_effect({"type": "volume_hud", "volume": val})

        elif topic == "voice.mute":
            with self._lock:
                self.voice_info["muted"] = bool(event.get("muted", False))

        elif topic == "voice.profile":
            with self._lock:
                self.voice_info["profile"] = str(event.get("profile", self.voice_info["profile"]))

        elif topic == "gesture.ready":
            with self._lock:
                self.gesture_info["online"] = True
            self._record_event("gesture", "SEN0202 三维手势传感器已上线")

        elif topic == "gesture.warning":
            with self._lock:
                self.gesture_info["warning"] = str(event.get("hint") or event.get("kind") or "")

        elif topic == "input.gesture":
            actions.extend(self._handle_gesture_event(event, has_pending_proposal=has_pending_proposal))

        elif topic == "input.touch":
            actions.extend(self._handle_touch_event(event))

        return {"actions": actions, "snapshot": self.snapshot(), "lightweight": False}

    def _handle_gesture_event(self, event: Dict[str, Any], *, has_pending_proposal: bool) -> List[Dict[str, Any]]:
        kind = str(event.get("kind") or "")
        actions: List[Dict[str, Any]] = []

        if kind == "position":
            nx = float(event.get("nx", 0.5))
            ny = float(event.get("ny", 0.5))
            nz = float(event.get("nz", 0.0))
            with self._lock:
                self.gesture_info["online"] = True
                self.gesture_info["hand_present"] = True
                self.gesture_info["gaze"] = {"x": nx, "y": ny, "z": nz, "active": True}
            if self.on_ui_effect:
                self.on_ui_effect({"type": "gaze_target", "x": nx, "y": ny, "z": nz})
            return actions

        label = GESTURE_LABELS_ZH.get(kind, kind)
        with self._lock:
            self.gesture_info["online"] = True
            self.gesture_info["last_kind"] = kind
            self.gesture_info["last_label"] = label
            self.gesture_info["last_ts"] = time.time()
            self.gesture_info["nonce"] += 1
            if kind == "approach":
                self.gesture_info["hand_present"] = True
                self.gesture_info["warning"] = ""
            elif kind == "leave":
                self.gesture_info["hand_present"] = False
                self.gesture_info["gaze"]["active"] = False

        if self.on_ui_effect and kind != "leave":
            self.on_ui_effect({"type": "gesture_hud", "kind": kind, "label": label})

        if kind == "approach":
            self._record_event("gesture", "手掌接近")
            if self.state in ("SLEEPING", "IDLE"):
                # Silent visual wake on hand approach so hovering/passing hands never spam beeps or fight servo.
                self.set_state("INTERACTING", reason="gesture_approach", hold_s=4.0, choreograph=False, line="嗨，我看到你的手啦～")
        elif kind == "leave":
            if self.state == "INTERACTING":
                self.set_state("IDLE", reason="gesture_leave", choreograph=False)
        elif kind == "flick_left":
            self._record_event("gesture", "向左挥动 · 向左切换")
            self._play_gesture_sfx("gesture", cooldown_s=0.4)
            self._run_relative_glance(-28, hold_s=0.16)
            self.set_state("INTERACTING", reason="flick_left", hold_s=2.0, choreograph=False)
            actions.append({"type": "ui_nav_step", "delta": -1})
        elif kind == "flick_right":
            if has_pending_proposal:
                self._record_event("gesture", "向右挥手 · 手势批准待确认提案")
                self._play_gesture_sfx("happy", cooldown_s=0.5)
                self._run_relative_nod_happy()
                self.set_state("HAPPY", reason="gesture_approve_proposal", hold_s=3.0, choreograph=False, line="手势已确认！正在为你执行～")
                actions.append({"type": "gesture_proposal_decision", "decision": "approve", "approved_by": "gesture_sen0202"})
            else:
                self._record_event("gesture", "向右挥动 · 向右切换")
                self._play_gesture_sfx("gesture", cooldown_s=0.4)
                self._run_relative_glance(+28, hold_s=0.16)
                self.set_state("INTERACTING", reason="flick_right", hold_s=2.0, choreograph=False)
                actions.append({"type": "ui_nav_step", "delta": 1})
        elif kind == "flick_up":
            if has_pending_proposal:
                self._record_event("gesture", "向上挥手 · 手势批准待确认提案")
                self._play_gesture_sfx("happy", cooldown_s=0.5)
                self._run_relative_nod_happy()
                self.set_state("HAPPY", reason="gesture_approve_proposal", hold_s=3.0, choreograph=False, line="手势已确认！正在为你执行～")
                actions.append({"type": "gesture_proposal_decision", "decision": "approve", "approved_by": "gesture_sen0202"})
            else:
                self._record_event("gesture", "向上挥动")
                self.voice.post_async("/wake", {"source": "gesture_flick_up"})
                self.set_state("LISTENING", reason="gesture_wake_listen", hold_s=10.0, line="请讲，我在听～")
        elif kind == "flick_down":
            if has_pending_proposal:
                self._record_event("gesture", "向下挥手 · 拒绝并收起提案")
                self._play_gesture_sfx("gesture", cooldown_s=0.5)
                self._run_relative_shake()
                self.set_state("IDLE", reason="gesture_reject_proposal", choreograph=False, line="好的，先帮你收起这条建议。")
                actions.append({"type": "gesture_proposal_decision", "decision": "reject", "approved_by": "gesture_sen0202"})
            elif self.voice_info.get("state") == "SPEAKING":
                self._record_event("gesture", "向下挥动 · 停止播报")
                self.voice.post_async("/stop", {"source": "gesture_flick_down"})
                self.set_state("IDLE", reason="gesture_stop_tts", line="好，我先停下来。")
            else:
                self._record_event("gesture", "向下挥动 · 回主页")
                self.set_state("IDLE", reason="gesture_home")
                actions.append({"type": "switch_room", "room": "now"})
        elif kind in ("airwheel_cw", "circle_cw"):
            self._record_event("gesture", "顺时针旋转 · 音量+")
            res = self.voice.post_sync("/volume", {"delta": 5})
            if res and "value" in res:
                with self._lock:
                    self.voice_info["volume"] = int(res["value"])
                if self.on_ui_effect:
                    self.on_ui_effect({"type": "volume_hud", "volume": int(res["value"])})
            self._run_relative_glance(+10, hold_s=0.14)
            self.set_state("INTERACTING", reason="airwheel_cw", hold_s=2.0, choreograph=False)
        elif kind in ("airwheel_ccw", "circle_ccw"):
            self._record_event("gesture", "逆时针旋转 · 音量-")
            res = self.voice.post_sync("/volume", {"delta": -5})
            if res and "value" in res:
                with self._lock:
                    self.voice_info["volume"] = int(res["value"])
                if self.on_ui_effect:
                    self.on_ui_effect({"type": "volume_hud", "volume": int(res["value"])})
            self._run_relative_glance(-10, hold_s=0.14)
            self.set_state("INTERACTING", reason="airwheel_ccw", hold_s=2.0, choreograph=False)
        elif kind == "touch_center":
            self._record_event("gesture", "中心电极抚摸互动")
            self._play_gesture_sfx("happy", cooldown_s=2.5)
            self.set_state("HAPPY", reason="touch_center", hold_s=3.2, line="嘿嘿，摸摸头很舒服～")
        elif kind == "touch_north":
            actions.append({"type": "switch_room", "room": "calendar"})
        elif kind == "touch_south":
            actions.append({"type": "switch_room", "room": "now"})
        elif kind == "touch_east":
            self._run_relative_glance(+22, hold_s=0.30)
            self.set_state("INTERACTING", reason="touch_east", hold_s=1.8, choreograph=False)
        elif kind == "touch_west":
            self._run_relative_glance(-22, hold_s=0.30)
            self.set_state("INTERACTING", reason="touch_west", hold_s=1.8, choreograph=False)

        return actions

    def _handle_touch_event(self, event: Dict[str, Any]) -> List[Dict[str, Any]]:
        action = str(event.get("action") or "")
        if action == "pet":
            self.voice.post_async("/sfx", {"name": "happy"})
            self.set_state("HAPPY", reason="touch_pet", hold_s=3.2, line="我在呢，今天也一起加油！")
        elif action == "wake":
            self.voice.post_async("/wake", {"source": "touch"})
            self.set_state("LISTENING", reason="touch_wake", hold_s=10.0, line="请讲，我在听～")
        elif action == "stop_voice":
            self.voice.post_async("/stop", {"source": "touch"})
            self.set_state("IDLE", reason="touch_stop")
        elif action == "sleep":
            self.voice.post_async("/sfx", {"name": "sleep"})
            self.set_state("SLEEPING", reason="touch_sleep", line="我先休息一会儿，轻触或挥手唤醒我。")
        elif action == "surprised":
            self.voice.post_async("/sfx", {"name": "surprised"})
            self.set_state("SURPRISED", reason="touch_surprise", hold_s=2.6, line="哇，发现什么好玩的事了吗？")
        return []

    # ------------------------------------------------------------------ periodic tick & proactive reminders
    def tick(self, *, calendar_events: Optional[List[Dict[str, Any]]] = None, pc_connected: bool = False) -> Optional[Dict[str, Any]]:
        """Periodic housekeeping: expire temporary states, auto-sleep, and proactive reminders."""
        now = time.monotonic()
        with self._lock:
            revert = self.revert_at
            cur = self.state
            idle_age = now - self.last_interaction_ts

        if revert is not None and now >= revert and cur not in ("IDLE", "SLEEPING"):
            self.set_state("IDLE", reason="hold_expired")

        # Gentle auto-sleep after long inactivity
        if cur == "IDLE" and idle_age >= self.sleep_timeout_s:
            self.set_state("SLEEPING", reason="inactivity_timeout")

        # Sync voice snapshot periodically with cooldown so offline voice never stalls ticks
        if not self.voice_info.get("online") and (
            self._last_voice_probe_ts == 0.0 or (now - self._last_voice_probe_ts) >= self.voice_probe_interval_s
        ):
            self._last_voice_probe_ts = now
            snap = self.voice.get_status()
            if snap:
                with self._lock:
                    self.voice_info["online"] = True
                    self.voice_info["volume"] = int(snap.get("volume", self.voice_info["volume"]))
                    self.voice_info["muted"] = bool(snap.get("muted", False))
                    self.voice_info["profile"] = str(snap.get("profile", self.voice_info["profile"]))

        # Emit objective upcoming calendar window signal (no hardcoded reminder prose; central agent decides)
        if calendar_events is not None and self.state != "SLEEPING":
            now_dt = datetime.datetime.now()
            self._reminded_events = {key for key in self._reminded_events if key[1] >= now_dt.date().isoformat()}
            for minutes, event in upcoming_events(calendar_events, now_dt, 30):
                key = (event["id"], event["date"], event["start_time"])
                if key in self._reminded_events:
                    continue
                self._reminded_events.add(key)
                return {
                    "type": "sensor_signal",
                    "signal": "upcoming_calendar_event",
                    "facts": {
                        "event_id": event.get("id"),
                        "title": event.get("title"),
                        "date": event.get("date"),
                        "start_time": event.get("start_time"),
                        "minutes_until": round(minutes, 1),
                    },
                }

        # Track objective continuous PC session duration (no hardcoded break reminder speech)
        if pc_connected:
            if self._work_active_since is None:
                self._work_active_since = now
        else:
            self._work_active_since = None

        return None

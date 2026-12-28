"""SEN0202 gesture service: turns MGC3130 frames into unified cross-process interaction events.

Deliberate separation of concerns:
  * `approach` / `leave` strictly report hand presence entering/leaving the electric field.
    They are NEVER promoted into flick/circle gestures.
  * `flick_left` / `flick_right` / `flick_up` / `flick_down` / `circle_cw` / `circle_ccw`
    come exclusively from MGC3130's onboard gesture classifier (`gesture_word`).
  * `airwheel_cw` / `airwheel_ccw` come from unwrapped 32-step AirWheel rotation deltas.
  * `touch_<electrode>` comes from TouchInfo electrode/tap bits with per-electrode cooldown.
  * `position` streams throttled normalized (nx, ny, nz) coordinates (unpersisted) so the
    character's gaze can subtly track the user's hand in real time.
"""
from __future__ import annotations

import argparse
from collections import deque
import json
import os
from pathlib import Path
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable, Deque, Dict, Optional, Tuple

from mgc3130 import (
    AIRWHEEL_STEPS,
    GESTURE_CIRCLE_CCW,
    GESTURE_CIRCLE_CW,
    GESTURE_EAST_TO_WEST,
    GESTURE_NORTH_TO_SOUTH,
    GESTURE_SOUTH_TO_NORTH,
    GESTURE_WEST_TO_EAST,
    MGC3130,
    SensorFrame,
)

VOICE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "voice"))
for p in (VOICE_DIR, "/opt/aura_x5/services/voice"):
    if p not in sys.path and os.path.isdir(p):
        sys.path.insert(0, p)

from event_bus import BUS  # noqa: E402

GESTURE_TO_EVENT = {
    GESTURE_WEST_TO_EAST: "flick_right",
    GESTURE_EAST_TO_WEST: "flick_left",
    GESTURE_SOUTH_TO_NORTH: "flick_up",
    GESTURE_NORTH_TO_SOUTH: "flick_down",
    GESTURE_CIRCLE_CW: "circle_cw",
    GESTURE_CIRCLE_CCW: "circle_ccw",
}

ROTATE_CHOICES = (0, 90, 180, 270)
# Clockwise physical mounting rotation of the SEN0202 board -> user-facing remap.
_FLICK_CW_90 = {
    "flick_up": "flick_right",
    "flick_right": "flick_down",
    "flick_down": "flick_left",
    "flick_left": "flick_up",
}
_ELECTRODE_CW_90 = {
    "north": "east",
    "east": "south",
    "south": "west",
    "west": "north",
    "center": "center",
}


def normalise_rotate(value: Any) -> int:
    try:
        deg = int(value) % 360
    except (TypeError, ValueError):
        return 0
    return deg if deg in ROTATE_CHOICES else 0


def rotate_xy(nx: float, ny: float, cw_deg: int) -> Tuple[float, float]:
    """Map raw sensor (nx, ny) in [0, 1] to user-facing (ux, uy) for a board mounted cw_deg clockwise."""
    deg = normalise_rotate(cw_deg)
    if deg == 90:
        return ny, 1.0 - nx
    if deg == 180:
        return 1.0 - nx, 1.0 - ny
    if deg == 270:
        return 1.0 - ny, nx
    return nx, ny


def rotate_flick(kind: str, cw_deg: int) -> str:
    if kind not in _FLICK_CW_90:
        return kind
    steps = normalise_rotate(cw_deg) // 90
    out = kind
    for _ in range(steps):
        out = _FLICK_CW_90[out]
    return out


def rotate_electrode(name: str, cw_deg: int) -> str:
    if name not in _ELECTRODE_CW_90:
        return name
    steps = normalise_rotate(cw_deg) // 90
    out = name
    for _ in range(steps):
        out = _ELECTRODE_CW_90[out]
    return out


def load_gesture_rotate(default: int = 90) -> int:
    env_val = os.environ.get("AURA_GESTURE_ROTATE")
    if env_val is not None:
        return normalise_rotate(env_val)
    cfg_path = Path(os.environ.get("AURA_GESTURE_CONFIG", "/opt/aura_x5/config/gesture.json"))
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "sensor_rotate" in data:
            return normalise_rotate(data["sensor_rotate"])
    except (OSError, ValueError):
        pass
    return normalise_rotate(default)


_OPPOSITE_FLICK = {
    "flick_left": "flick_right",
    "flick_right": "flick_left",
    "flick_up": "flick_down",
    "flick_down": "flick_up",
}


@dataclass
class GestureConfig:
    bus: int = 5
    addr: int = 0x42
    sensor_rotate: int = 90  # SEN0202 pins facing left = 90 deg clockwise mounting rotation
    poll_interval_s: float = 0.006
    approach_confirm_frames: int = 3
    leave_confirm_frames: int = 10
    same_dir_cooldown_s: float = 0.65       # allows quick repeated swipes in the SAME direction without double-firing
    opposite_dir_cooldown_s: float = 1.35   # exceeds 1.04s servo glance-and-return so return-stroke never reverses mid-turn
    gesture_cooldown_s: float = 0.60
    touch_cooldown_s: float = 0.90
    touch_suppress_after_flick_s: float = 1.15
    position_interval_s: float = 0.14
    airwheel_step_threshold: int = 5  # 32 steps per rotation -> ~56 degrees
    airwheel_reset_s: float = 1.2
    occlusion_warn_s: float = 4.0
    # Episode-based horizontal swipe detector (one gesture per pass, peak-to-current segment)
    enable_trajectory_swipe: bool = True
    swipe_entry_skip_frames: int = 2        # drop initial unstable edge-entry frames
    swipe_window_s: float = 0.60
    swipe_min_duration_s: float = 0.06
    swipe_max_gap_s: float = 0.24           # gap > 240ms ends current pass and re-arms
    idle_leave_s: float = 0.32              # MGC3130 stops emitting frames when hand leaves -> trigger leave/reset
    swipe_min_samples: int = 4
    swipe_horiz_min_delta: float = 0.28     # reliable sweep threshold across skewed field
    swipe_horiz_axis_ratio: float = 1.05    # require horizontal displacement to dominate vertical motion (stops diagonal misfires)
    swipe_enable_vertical: bool = False     # disable trajectory up/down so lowering hand never fires flick_down
    swipe_vert_min_delta: float = 0.45
    swipe_vert_axis_ratio: float = 2.0
    swipe_min_straightness: float = 0.70
    swipe_min_speed: float = 0.55           # normalized units / second
    swipe_rearm_idle_s: float = 1.25        # if hand stays in field, require stillness past servo glance before re-arm
    enable_airwheel: bool = False           # AirWheel hijacks horizontal arcs and clears swipe trajectory
    enable_gestures: bool = True
    allow_hw_vertical_flick: bool = False   # prevent stray MGC3130 HMM flick_down from resetting page to home
    print_raw: bool = False


class GestureService:
    def __init__(self, config: GestureConfig | None = None, on_event: Optional[Callable[[Dict[str, Any]], None]] = None):
        self.cfg = config or GestureConfig()
        self.bus = BUS
        self.on_event = on_event
        self.dev = MGC3130(self.cfg.bus, self.cfg.addr)
        self._running = False
        self.hand_present = False
        self._approach_streak = 0
        self._leave_streak = 0
        self._last_gesture: Dict[str, float] = {}
        self._last_any_flick_ts: float = 0.0
        self._last_flick_kind: str = ""
        self._last_touch: Dict[str, float] = {}
        self._last_pos_ts = 0.0
        self._traj: Deque[Tuple[float, float, float, float]] = deque(maxlen=48)
        self._pass_entry_frames: int = 0
        self._pass_locked: bool = False     # True after firing once in this pass until hand leaves or idles
        self._last_valid_pos_ts: float = 0.0
        self._airwheel_last: Optional[int] = None
        self._airwheel_accum = 0
        self._airwheel_last_ts = 0.0
        self._z_sat_since: Optional[float] = None
        self._occlusion_reported = False
        self.stats = {"frames": 0, "events": 0, "read_errors": 0, "hw_flicks": 0, "traj_flicks": 0}

    def _emit(self, kind: str, *, persist: bool = True, **payload: Any) -> Dict[str, Any]:
        event = {"kind": kind, "source": "gesture", **payload}
        if persist:
            self.stats["events"] += 1
        self.bus.publish("input.gesture", event, persist=persist, forward=True)
        if self.on_event and persist:
            self.on_event(event)
        return event

    def start(self) -> None:
        self.dev.open()
        if self.cfg.enable_gestures:
            self.dev.enable_all_gestures()
            time.sleep(0.15)
        self.dev.enable_airwheel(bool(self.cfg.enable_airwheel))
        time.sleep(0.15)
        self.bus.publish(
            "gesture.ready",
            {
                "bus": self.cfg.bus,
                "addr": hex(self.cfg.addr),
                "sensor_rotate": self.cfg.sensor_rotate,
                "airwheel": self.cfg.enable_airwheel,
                "gestures": self.cfg.enable_gestures,
            },
        )

    def stop(self) -> None:
        self._running = False
        self.dev.close()

    def _user_xy(self, frame: SensorFrame) -> Tuple[float, float]:
        return rotate_xy(frame.x / 65535.0, frame.y / 65535.0, self.cfg.sensor_rotate)

    def _handle_presence(self, frame: SensorFrame) -> None:
        present = frame.position_valid or frame.touching
        now = time.monotonic()

        # Detect prolonged z-saturation (object/cable resting on electrode).
        if frame.position_valid and frame.z >= 65400:
            if self._z_sat_since is None:
                self._z_sat_since = now
            elif not self._occlusion_reported and (now - self._z_sat_since) >= self.cfg.occlusion_warn_s:
                self._occlusion_reported = True
                self.bus.publish(
                    "gesture.warning",
                    {"kind": "z_saturated", "z": frame.z, "hint": "check for cable/housing close to SEN0202 electrode"},
                )
        else:
            self._z_sat_since = None
            self._occlusion_reported = False

        if present:
            self._leave_streak = 0
            self._approach_streak += 1
            ux, uy = self._user_xy(frame)
            if not self.hand_present and self._approach_streak >= self.cfg.approach_confirm_frames:
                self.hand_present = True
                self._emit(
                    "approach",
                    x=frame.x,
                    y=frame.y,
                    z=frame.z,
                    nx=round(ux, 3),
                    ny=round(uy, 3),
                    nz=round(frame.z / 65535.0, 3),
                )
            elif self.hand_present and frame.position_valid and (now - self._last_pos_ts) >= self.cfg.position_interval_s:
                self._last_pos_ts = now
                self._emit(
                    "position",
                    persist=False,
                    nx=round(ux, 3),
                    ny=round(uy, 3),
                    nz=round(frame.z / 65535.0, 3),
                )
        else:
            self._approach_streak = 0
            if self.hand_present:
                self._leave_streak += 1
                if self._leave_streak >= self.cfg.leave_confirm_frames:
                    self.hand_present = False
                    self._reset_pass()
                    self._emit("leave")

    def _reset_pass(self) -> None:
        self._traj.clear()
        self._pass_entry_frames = 0
        self._pass_locked = False

    def _emit_flick(self, kind: str, now: float, *, detector: str, **extra: Any) -> bool:
        elapsed = now - self._last_any_flick_ts
        if self._last_flick_kind:
            if kind == _OPPOSITE_FLICK.get(self._last_flick_kind):
                # Strongly block return-stroke in the opposite direction after a swipe
                if elapsed < self.cfg.opposite_dir_cooldown_s:
                    return False
            elif elapsed < self.cfg.same_dir_cooldown_s:
                return False
        elif elapsed < self.cfg.gesture_cooldown_s:
            return False

        self._last_gesture[kind] = now
        self._last_any_flick_ts = now
        self._last_flick_kind = kind
        self._traj.clear()
        self._pass_locked = True
        if detector == "hw_hmm":
            self.stats["hw_flicks"] += 1
        else:
            self.stats["traj_flicks"] += 1
        self._emit(kind, detector=detector, **extra)
        return True

    def _handle_gesture(self, frame: SensorFrame, now: float) -> bool:
        if not frame.has_gesture:
            return False
        raw_kind = GESTURE_TO_EVENT.get(frame.gesture_id)
        if raw_kind is None:
            return False
        kind = rotate_flick(raw_kind, self.cfg.sensor_rotate)
        if kind in ("flick_up", "flick_down") and not self.cfg.allow_hw_vertical_flick:
            return False
        if kind.startswith("flick_"):
            if self._pass_locked:
                return False
            return self._emit_flick(
                kind,
                now,
                detector="hw_hmm",
                raw_kind=raw_kind,
                gesture_id=frame.gesture_id,
                gesture_word=hex(frame.gesture_word),
            )
        if not self.cfg.enable_airwheel and kind in ("circle_cw", "circle_ccw"):
            return False
        last = self._last_gesture.get(kind, 0.0)
        if now - last < self.cfg.gesture_cooldown_s:
            return False
        self._last_gesture[kind] = now
        self._emit(kind, detector="hw_hmm", gesture_id=frame.gesture_id, gesture_word=hex(frame.gesture_word))
        return True

    def _recent_motion_span(self, now: float, window_s: float = 0.35) -> float:
        pts = [p for p in self._traj if (now - p[0]) <= window_s]
        if len(pts) < 2:
            return 0.0
        xs = [p[1] for p in pts]
        ys = [p[2] for p in pts]
        return max(max(xs) - min(xs), max(ys) - min(ys))

    def _handle_trajectory_swipe(self, frame: SensorFrame, now: float) -> bool:
        if not self.cfg.enable_trajectory_swipe:
            return False
        if not frame.position_valid:
            if self._last_valid_pos_ts and (now - self._last_valid_pos_ts) > self.cfg.swipe_max_gap_s:
                self._reset_pass()
            return False

        # Start a fresh pass if there was a clear gap since the previous hand presence.
        if self._last_valid_pos_ts and (now - self._last_valid_pos_ts) > self.cfg.swipe_max_gap_s:
            self._reset_pass()
        self._last_valid_pos_ts = now

        if self.cfg.enable_airwheel and frame.airwheel_valid:
            self._traj.clear()
            return False

        # One-gesture-per-pass lock: after firing once, ignore the rest of the same pass
        # (including return stroke) until the hand leaves OR stays still past swipe_rearm_idle_s.
        if self._pass_locked:
            ux_chk, uy_chk = self._user_xy(frame)
            self._traj.append((now, ux_chk, uy_chk, frame.z / 65535.0))
            cutoff_chk = now - self.cfg.swipe_window_s
            while self._traj and self._traj[0][0] < cutoff_chk:
                self._traj.popleft()
            if (
                (now - self._last_any_flick_ts) >= self.cfg.swipe_rearm_idle_s
                and self._recent_motion_span(now, window_s=0.35) < 0.08
            ):
                self._pass_locked = False
                self._traj.clear()
            else:
                return False

        # Drop the first couple of unstable edge frames right as the hand enters the field.
        self._pass_entry_frames += 1
        if self._pass_entry_frames <= self.cfg.swipe_entry_skip_frames:
            return False

        ux, uy = self._user_xy(frame)
        nz = frame.z / 65535.0
        self._traj.append((now, ux, uy, nz))

        cutoff = now - self.cfg.swipe_window_s
        while self._traj and self._traj[0][0] < cutoff:
            self._traj.popleft()

        if len(self._traj) < self.cfg.swipe_min_samples:
            return False

        # Evaluate peak-to-current sub-segments so a brief wind-up or hover before swiping
        # does not ruin displacement or straightness in either direction.
        pts = list(self._traj)
        last_idx = len(pts) - 1
        t1, x1, y1, _ = pts[last_idx]

        # Candidate 1: swipe right (from min-x trough to current)
        # Candidate 2: swipe left  (from max-x peak to current)
        min_x_idx = min(range(last_idx), key=lambda i: pts[i][1])
        max_x_idx = max(range(last_idx), key=lambda i: pts[i][1])

        best_cand = None
        for start_idx in (min_x_idx, max_x_idx):
            seg_len = last_idx - start_idx + 1
            if seg_len < self.cfg.swipe_min_samples:
                continue
            t0, x0, y0, _ = pts[start_idx]
            dt = t1 - t0
            if dt < self.cfg.swipe_min_duration_s:
                continue
            dx = x1 - x0
            dy = y1 - y0
            adx = abs(dx)
            ady = abs(dy)
            if adx < self.cfg.swipe_horiz_min_delta or adx < ady * self.cfg.swipe_horiz_axis_ratio:
                continue
            path = sum(abs(pts[i][1] - pts[i - 1][1]) for i in range(start_idx + 1, last_idx + 1))
            straightness = adx / path if path > 1e-6 else 0.0
            speed = adx / dt
            if straightness >= self.cfg.swipe_min_straightness and speed >= self.cfg.swipe_min_speed:
                if best_cand is None or adx > best_cand[0]:
                    best_cand = (adx, dx, dy, dt, speed, x0, x1)

        if best_cand is not None:
            _, dx, dy, dt, speed, x0, x1 = best_cand
            kind = "flick_right" if dx > 0 else "flick_left"
            return self._emit_flick(
                kind,
                now,
                detector="trajectory",
                dx=round(dx, 3),
                dy=round(dy, 3),
                dt=round(dt, 3),
                speed=round(speed, 2),
                span=f"{x0:.2f}->{x1:.2f}",
            )

        if self.cfg.swipe_enable_vertical:
            t0, x0, y0, _ = pts[0]
            dt = t1 - t0
            if dt >= self.cfg.swipe_min_duration_s:
                dx = x1 - x0
                dy = y1 - y0
                adx = abs(dx)
                ady = abs(dy)
                if ady >= self.cfg.swipe_vert_min_delta and ady >= adx * self.cfg.swipe_vert_axis_ratio:
                    path = sum(abs(pts[i][2] - pts[i - 1][2]) for i in range(1, len(pts)))
                    straightness = ady / path if path > 1e-6 else 0.0
                    speed = ady / dt
                    if straightness >= self.cfg.swipe_min_straightness and speed >= self.cfg.swipe_min_speed:
                        kind = "flick_up" if dy > 0 else "flick_down"
                        return self._emit_flick(
                            kind,
                            now,
                            detector="trajectory",
                            dx=round(dx, 3),
                            dy=round(dy, 3),
                            dt=round(dt, 3),
                            speed=round(speed, 2),
                        )
        return False

    def _handle_touch(self, frame: SensorFrame, now: float) -> None:
        # Suppress stray electrode touches right after a flick or while a hand is actively swiping.
        if (now - self._last_any_flick_ts) < self.cfg.touch_suppress_after_flick_s:
            return
        if self._recent_motion_span(now) > 0.16:
            return

        tapped = [rotate_electrode(e, self.cfg.sensor_rotate) for e in frame.tapped_electrodes]
        touched = [rotate_electrode(e, self.cfg.sensor_rotate) for e in frame.touched_electrodes]
        # Require an intentional tap for edge electrodes (north/south/east/west) so passing hands
        # never hijack page navigation; allow steady center touch for petting when hand is still.
        if tapped:
            primary = tapped[0]
            is_tap = True
        elif "center" in touched and self._recent_motion_span(now) < 0.08:
            primary = "center"
            is_tap = False
        else:
            return

        key = f"touch_{primary}"
        if now - self._last_touch.get(key, 0.0) < self.cfg.touch_cooldown_s:
            return
        self._last_touch[key] = now
        self._emit(key, electrode=primary, tap=is_tap, touch_raw=hex(frame.touch))

    def _handle_airwheel(self, frame: SensorFrame) -> None:
        if not frame.airwheel_valid:
            self._airwheel_last = None
            self._airwheel_accum = 0
            return
        angle = frame.airwheel_angle
        now = time.monotonic()
        if self._airwheel_last is None or (now - self._airwheel_last_ts) > self.cfg.airwheel_reset_s:
            self._airwheel_last = angle
            self._airwheel_accum = 0
            self._airwheel_last_ts = now
            return

        delta = angle - self._airwheel_last
        if delta > AIRWHEEL_STEPS // 2:
            delta -= AIRWHEEL_STEPS
        elif delta < -(AIRWHEEL_STEPS // 2):
            delta += AIRWHEEL_STEPS
        self._airwheel_last = angle
        self._airwheel_last_ts = now
        self._airwheel_accum += delta

        if abs(self._airwheel_accum) >= self.cfg.airwheel_step_threshold:
            kind = "airwheel_cw" if self._airwheel_accum > 0 else "airwheel_ccw"
            steps = self._airwheel_accum
            self._airwheel_accum = 0
            self._emit(kind, steps=steps, degrees=round(abs(steps) * 360.0 / AIRWHEEL_STEPS, 1))

    def process_frame(self, frame: SensorFrame, now: Optional[float] = None) -> None:
        ts = time.monotonic() if now is None else now
        self.stats["frames"] += 1
        if self.cfg.print_raw:
            print("[gesture.raw]", frame.to_dict(), flush=True)
        self._handle_presence(frame)
        hw_fired = self._handle_gesture(frame, ts)
        if not hw_fired:
            self._handle_trajectory_swipe(frame, ts)
        self._handle_touch(frame, ts)
        self._handle_airwheel(frame)

    def _on_idle_timeout(self, now: float) -> None:
        """Called when MGC3130 stops emitting frames (auto-sleep after hand leaves field)."""
        if self._last_valid_pos_ts and (now - self._last_valid_pos_ts) >= self.cfg.idle_leave_s:
            self._reset_pass()
            self._last_valid_pos_ts = 0.0
            self._approach_streak = 0
            self._leave_streak = 0
            if self.hand_present:
                self.hand_present = False
                self._emit("leave")

    def run(self, duration: Optional[float] = None) -> None:
        self._running = True
        t0 = time.monotonic()
        last_hb = t0
        try:
            while self._running:
                now = time.monotonic()
                if duration is not None and (now - t0) >= duration:
                    break
                if (now - last_hb) >= 15.0:
                    last_hb = now
                    self.bus.publish(
                        "gesture.ready",
                        {"bus": self.cfg.bus, "addr": hex(self.cfg.addr), "heartbeat": True},
                        persist=False,
                        forward=True,
                    )
                frame = self.dev.poll(timeout=self.cfg.poll_interval_s)
                if frame is not None:
                    self.process_frame(frame)
                else:
                    self._on_idle_timeout(time.monotonic())
        finally:
            self.stats["read_errors"] = self.dev.read_errors


def main() -> int:
    parser = argparse.ArgumentParser(description="AURA-X5 SEN0202 gesture service")
    parser.add_argument("--duration", type=float, default=None, help="Run for N seconds then exit")
    parser.add_argument("--raw", action="store_true", help="Print every decoded frame")
    parser.add_argument("--rotate", type=int, default=None, help="Clockwise board rotation (0/90/180/270)")
    args = parser.parse_args()

    def on_event(ev: Dict[str, Any]) -> None:
        print("[gesture] %s" % ev, flush=True)

    rot = normalise_rotate(args.rotate) if args.rotate is not None else load_gesture_rotate(default=90)
    svc = GestureService(GestureConfig(sensor_rotate=rot, print_raw=args.raw), on_event=on_event)
    svc.start()
    print(f"[gesture] service started (sensor_rotate={rot})", flush=True)
    try:
        svc.run(duration=args.duration)
    except KeyboardInterrupt:
        pass
    finally:
        svc.stop()
        print("[gesture] stats: %s" % svc.stats, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

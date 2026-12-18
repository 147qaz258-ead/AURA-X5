"""FollowController: turn the tracked face offset into servo target motion.

The servo has no position feedback, so this is an incremental visual closed loop:
every control tick the face offset produces a small, rate-limited change to the
commanded angle. Nothing here assumes the servo reached a previous command.

Dead zone, per-step rate limit, mechanical limits and a minimum control period
keep the head from hunting or twitching.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, asdict
from typing import Optional

from .target_tracker import TrackerOutput


@dataclass
class FollowConfig:
    enabled: bool = False
    sensitivity: float = 1.3      # scales the gain; 0.3 .. 2.5
    deadzone: float = 0.06        # normalised |offset| below which nothing moves
    gain_deg: float = 22.0        # degrees per unit normalised offset (before sensitivity)
    max_step_deg: float = 8.0     # max degrees per control tick
    min_period_s: float = 0.12    # min seconds between servo commands
    min_angle: int = 30
    max_angle: int = 150
    center_angle: int = 90
    lock_hits: int = 2            # consecutive detections required before the head moves
    # Direction calibration. With the sign-aware step, face-right raises the angle
    # and face-left lowers it; flip this if the camera is mounted mirrored.
    invert: bool = False
    recenter_after_s: float = 6.0  # 0 disables auto recentre when target is gone
    recenter_step_deg: float = 2.5

    def sanitized(self) -> "FollowConfig":
        self.sensitivity = max(0.3, min(2.5, float(self.sensitivity)))
        self.deadzone = max(0.02, min(0.4, float(self.deadzone)))
        self.max_step_deg = max(0.5, min(15.0, float(self.max_step_deg)))
        self.gain_deg = max(2.0, min(45.0, float(self.gain_deg)))
        self.min_period_s = max(0.06, min(1.0, float(self.min_period_s)))
        self.recenter_after_s = max(0.0, float(self.recenter_after_s))
        self.recenter_step_deg = max(0.5, min(6.0, float(self.recenter_step_deg)))
        self.lock_hits = max(1, min(10, int(self.lock_hits)))
        return self


class FollowController:
    def __init__(self, config: Optional[FollowConfig] = None) -> None:
        self.config = (config or FollowConfig()).sanitized()
        self.angle: float = float(self.config.center_angle)
        self.last_offset: float = 0.0
        self.last_step: float = 0.0
        self.last_command_at: float = 0.0
        self.commands_sent: int = 0
        self.state: str = "idle"  # idle | tracking | deadzone | lost | chasing | recentring | disabled
        self._last_locked_at: Optional[float] = None
        self._exit_sign: int = 0
        self._chase_steps_taken: int = 0

    # ---- configuration --------------------------------------------
    def update_config(self, **kwargs) -> FollowConfig:
        for key, value in kwargs.items():
            if hasattr(self.config, key) and value is not None:
                setattr(self.config, key, value)
        self.config.sanitized()
        self.angle = min(self.config.max_angle, max(self.config.min_angle, self.angle))
        return self.config

    def set_angle(self, angle: float) -> float:
        self.angle = min(self.config.max_angle, max(self.config.min_angle, float(angle)))
        return self.angle

    # ---- control ---------------------------------------------------
    def _maybe_recenter(self, now: float, lost_elapsed: float, fallback_state: str) -> Optional[float]:
        cfg = self.config
        if cfg.recenter_after_s > 0 and lost_elapsed >= cfg.recenter_after_s:
            delta = cfg.recenter_step_deg
            diff = abs(self.angle - cfg.center_angle)
            if diff <= delta:
                delta = diff
            if delta < 0.05:
                self._last_locked_at = None
                self.state = fallback_state
                self.last_step = 0.0
                return None
            step = -delta if self.angle > cfg.center_angle else delta
            self.angle = min(cfg.max_angle, max(cfg.min_angle, self.angle + step))
            self.last_step = step
            self.last_command_at = now
            self.commands_sent += 1
            self.state = "recentring"
            return self.angle
        self.state = fallback_state
        self.last_step = 0.0
        return None

    def step(self, tracker_out: TrackerOutput, frame_width: int, now: Optional[float] = None) -> Optional[float]:
        """Return the new commanded angle, or None when no command should be sent."""
        now = now if now is not None else time.monotonic()
        cfg = self.config

        if not cfg.enabled:
            self.state = "disabled"
            self.last_step = 0.0
            return None

        if now - self.last_command_at < cfg.min_period_s:
            return None

        track = tracker_out.track
        if track is None:
            self.last_offset = 0.0
            if self._last_locked_at is not None:
                return self._maybe_recenter(now, now - self._last_locked_at, "idle")
            # nothing locked at all: hold position, never sweep
            self.state = "idle"
            self.last_step = 0.0
            return None

        if tracker_out.state == "lost":
            self.last_offset = 0.0
            lost_elapsed = max(
                tracker_out.lost_for,
                (now - self._last_locked_at) if self._last_locked_at is not None else 0.0,
            )
            # If the user's head exited rapidly through the left/right frame edge,
            # take up to 3 gentle directional chase steps to re-acquire them.
            if self._exit_sign != 0 and self._chase_steps_taken < 3 and lost_elapsed <= 1.2:
                step = min(7.0, cfg.max_step_deg) * (1 if self._exit_sign > 0 else -1)
                if cfg.invert:
                    step = -step
                next_angle = min(cfg.max_angle, max(cfg.min_angle, self.angle + step))
                if abs(next_angle - self.angle) >= 0.5:
                    self.angle = next_angle
                    self.last_step = step
                    self.last_command_at = now
                    self.commands_sent += 1
                    self._chase_steps_taken += 1
                    self.state = "chasing"
                    return self.angle
            return self._maybe_recenter(now, lost_elapsed, "lost")

        self._last_locked_at = now
        self._chase_steps_taken = 0
        half = frame_width / 2.0 or 1.0
        offset = (track.cx - half) / half  # -1 .. 1, positive = face on the right
        self.last_offset = offset
        if abs(offset) >= 0.30:
            self._exit_sign = 1 if offset > 0 else -1
        else:
            self._exit_sign = 0

        if abs(offset) <= cfg.deadzone:
            self.state = "deadzone"
            self.last_step = 0.0
            return None

        # A freshly acquired track must survive a few frames before the head moves,
        # so a one-off false positive never twitches the servo.
        if track.hits < cfg.lock_hits:
            self.state = "acquiring"
            self.last_step = 0.0
            return None

        magnitude = abs(offset) - cfg.deadzone
        # Boost gain near the outer frame boundary so narrow-FOV cameras catch up before target exits.
        edge_boost = 1.45 if abs(offset) >= 0.45 else 1.0
        step = cfg.gain_deg * cfg.sensitivity * magnitude * edge_boost
        step = min(step, cfg.max_step_deg)
        # Sign matters: the head must turn toward the face, not in one fixed
        # direction. Positive offset (face right) increases the angle, unless the
        # mount is mirrored and `invert` flips it.
        step = step if offset > 0 else -step
        if cfg.invert:
            step = -step

        self.angle = min(cfg.max_angle, max(cfg.min_angle, self.angle + step))
        self.last_step = step
        self.last_command_at = now
        self.commands_sent += 1
        self.state = "tracking"
        return self.angle

    def status(self) -> dict:
        cfg = asdict(self.config)
        return {
            "config": cfg,
            "angle": round(self.angle, 1),
            "offset": round(self.last_offset, 4),
            "last_step_deg": round(self.last_step, 2),
            "commands_sent": self.commands_sent,
            "state": self.state,
        }

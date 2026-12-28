"""ServoController: the single owner of the pan servo PWM channel.

Every path in AURA-X5 (web manual control, face-follow loop, agent gestures)
must go through this object. It wraps the already commissioned
TurntableController/NativePWMBackend and arbitrates between manual and
automatic control so two callers can never fight over board pin 32.

Hardware smoothness & noise-suppression guarantees:
  * A single lock-step 50Hz (20ms monotonic-deadline) motion thread drives all
    multi-segment gesture/emote trajectories and smooth glides so competing
    threads never fight over pin 32 and frame cadence stays jitter-free.
  * Intermediate 50Hz interpolation frames bypass disk/WebSocket trace writes
    (preventing 30-80ms SD-card stalls on the control loop).
  * After motion settles for `idle_detach_s` (default 0.45s), hardware PWM
    output is automatically disabled (`stop_output()`) so the MG996R H-bridge
    stops drawing holding/hunting current and eliminates continuous electrical
    buzz on the shared 5V/GND audio rail.

The servo has no position feedback: `angle` is the last commanded target only.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime
import math
import threading
import time
from typing import Any, Callable, List, Optional, Sequence, Tuple

MIN_ANGLE = 30
MAX_ANGLE = 150
CENTER_ANGLE = 90

OWNER_NONE = "none"
OWNER_MANUAL = "manual"
OWNER_AUTO = "auto"

DEFAULT_FRAME_DT_S = 0.02       # 50Hz hardware PWM frame period
DEFAULT_IDLE_DETACH_S = 0.45    # settle window before disabling PWM to silence 5V/audio buzz
DEFAULT_GLIDE_SPEED_DPS = 54.0  # deg/s cap for smooth manual / follow / agent moves
DEFAULT_GLIDE_ACCEL_DPS2 = 220.0


def clamp_angle(angle: float) -> int:
    return max(MIN_ANGLE, min(MAX_ANGLE, int(round(angle))))


class ServoController:
    def __init__(
        self,
        turntable,
        blocked: Optional[Callable[[], bool]] = None,
        min_angle: int = MIN_ANGLE,
        max_angle: int = MAX_ANGLE,
        on_trace: Optional[Callable[[dict[str, Any]], None]] = None,
        idle_detach_s: float = DEFAULT_IDLE_DETACH_S,
        on_motion_change: Optional[Callable[[bool, float], None]] = None,
    ) -> None:
        self._tt = turntable
        self._blocked = blocked or (lambda: False)
        self._on_trace = on_trace
        self._on_motion_change = on_motion_change
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self.min_angle = min_angle
        self.max_angle = max_angle
        self.owner = OWNER_NONE
        self.angle: float = float(CENTER_ANGLE)
        self.target_angle: float = float(CENTER_ANGLE)
        self.last_command_at = 0.0
        self.commands = 0
        self.rejected = 0
        self.last_error: Optional[str] = None
        self.output_active = False
        self.idle_detach_s = max(0.0, float(idle_detach_s))
        self.auto_detach_count = 0
        self._preempt_auto_until = 0.0
        self._traj_preempt_active = False
        self._trace_seq = 0
        self._trace: deque[dict[str, Any]] = deque(maxlen=120)

        # Single 50Hz motion runner state
        self._motion_seq = 0
        self._motion_kind = "idle"  # idle | trajectory | glide
        self._is_moving = False
        self._detach_at = 0.0
        self._traj_steps: List[Tuple[float, float]] = []
        self._traj_meta: dict[str, Any] = {}
        self._glide_target: Optional[float] = None
        self._glide_speed_dps: float = DEFAULT_GLIDE_SPEED_DPS
        self._glide_vel_dps: float = 0.0
        self._glide_meta: dict[str, Any] = {}
        self._worker_stop = False
        self._worker: Optional[threading.Thread] = None

    def set_trace_callback(self, cb: Optional[Callable[[dict[str, Any]], None]]) -> None:
        with self._lock:
            self._on_trace = cb

    def set_motion_callback(self, cb: Optional[Callable[[bool, float], None]]) -> None:
        with self._lock:
            self._on_motion_change = cb

    def _notify_motion(self, moving: bool, est_duration_s: float = 0.0) -> None:
        cb = self._on_motion_change
        if cb is not None:
            try:
                cb(bool(moving), max(0.0, float(est_duration_s)))
            except Exception:
                pass

    def _ensure_worker_locked(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker_stop = False
        t = threading.Thread(target=self._motion_loop, name="servo-motion-50hz", daemon=True)
        self._worker = t
        t.start()

    def close(self) -> None:
        with self._lock:
            self._worker_stop = True
            self._motion_seq += 1
            self._motion_kind = "idle"
            self._cond.notify_all()
        worker = self._worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=1.0)
        self.stop_output()

    def _record_trace(
        self,
        *,
        source: str,
        actor: str,
        reason: str,
        from_angle: float,
        requested_angle: float,
        applied_angle: float,
        ok: bool,
        error: Optional[str],
        owner_before: str,
        owner_after: str,
        force: bool,
    ) -> None:
        self._trace_seq += 1
        entry = {
            "seq": self._trace_seq,
            "ts": round(time.time(), 3),
            "time": datetime.now().strftime("%H:%M:%S.%f")[:-3],
            "source": source,
            "actor": actor or source,
            "reason": reason or source,
            "from_angle": round(float(from_angle), 2),
            "requested_angle": round(float(requested_angle), 2),
            "applied_angle": round(float(applied_angle), 2),
            "delta_deg": round(float(applied_angle) - float(from_angle), 2),
            "ok": bool(ok),
            "error": error,
            "owner_before": owner_before,
            "owner_after": owner_after,
            "force": bool(force),
        }
        self._trace.append(entry)
        cb = self._on_trace
        if cb is not None:
            try:
                cb(entry)
            except Exception:
                pass

    def recent_trace(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._trace)[-max(1, min(120, int(limit))) :]

    # ---- ownership -------------------------------------------------
    def claim(self, owner: str) -> None:
        with self._lock:
            self.owner = owner

    def release(self, owner: str) -> None:
        with self._lock:
            if self.owner == owner:
                self.owner = OWNER_NONE

    def preempt_auto(self, duration_s: float) -> None:
        """Temporarily yield auto face-follow so an embodied gesture glance can finish cleanly."""
        with self._lock:
            until = time.monotonic() + max(0.0, float(duration_s))
            if until > self._preempt_auto_until:
                self._preempt_auto_until = until

    def is_auto_preempted(self, now: Optional[float] = None) -> bool:
        t = time.monotonic() if now is None else now
        with self._lock:
            return bool(self._traj_preempt_active) or t < self._preempt_auto_until

    @property
    def is_moving(self) -> bool:
        with self._lock:
            return self._is_moving

    @property
    def available(self) -> bool:
        try:
            return bool(self._tt.is_connected)
        except Exception:
            return False

    # ---- internal low-latency hardware write -----------------------
    def _check_access_locked(
        self,
        *,
        source: Optional[str],
        force: bool,
        req_angle: float,
        reason: str,
        actor: str,
    ) -> Optional[dict]:
        src_label = source or "unknown"
        actor_label = actor or src_label
        from_angle = float(self.angle)
        owner_before = self.owner
        if self._blocked():
            self.rejected += 1
            self.last_error = "blocked by kill switch"
            self._record_trace(
                source=src_label, actor=actor_label, reason=reason,
                from_angle=from_angle, requested_angle=req_angle, applied_angle=from_angle,
                ok=False, error=self.last_error, owner_before=owner_before, owner_after=self.owner, force=force,
            )
            return {"ok": False, "error": self.last_error, "angle": self.angle}
        if source is not None and self.owner not in (OWNER_NONE, source) and not force:
            self.rejected += 1
            self.last_error = f"servo owned by {self.owner}"
            self._record_trace(
                source=src_label, actor=actor_label, reason=reason,
                from_angle=from_angle, requested_angle=req_angle, applied_angle=from_angle,
                ok=False, error=self.last_error, owner_before=owner_before, owner_after=self.owner, force=force,
            )
            return {"ok": False, "error": self.last_error, "angle": self.angle}
        if not self.available:
            self.rejected += 1
            self.last_error = "PWM backend unavailable"
            self._record_trace(
                source=src_label, actor=actor_label, reason=reason,
                from_angle=from_angle, requested_angle=req_angle, applied_angle=from_angle,
                ok=False, error=self.last_error, owner_before=owner_before, owner_after=self.owner, force=force,
            )
            return {"ok": False, "error": self.last_error, "angle": self.angle}
        return None

    def _write_hw_locked(
        self,
        target: float,
        *,
        source: Optional[str],
        force: bool,
    ) -> Tuple[bool, float, Optional[str]]:
        """Write duty cycle directly to hardware backend with minimal overhead (<0.15ms)."""
        clamped = round(max(float(self.min_angle), min(float(self.max_angle), float(target))), 2)
        try:
            applied = self._tt.set_angle(clamped)
            # Fast path avoids allocating TurntableStatus twice per 20ms frame.
            if hasattr(self._tt, "_last_accepted"):
                ok = getattr(self._tt, "_last_accepted") is True
                err = getattr(self._tt, "_error", None)
            else:
                st = self._tt.status()
                ok = st.command_accepted is True
                err = st.error
            self.last_error = err
        except Exception as exc:
            self.rejected += 1
            self.last_error = str(exc)
            return False, float(self.angle), self.last_error

        self.angle = round(float(applied), 2) if isinstance(applied, (int, float)) else clamped
        self.commands += 1
        self.last_command_at = time.monotonic()
        self.output_active = True
        # Preserve OWNER_AUTO when an agent gesture briefly preempts the servo.
        if source and not (force and self.owner == OWNER_AUTO and source == "agent"):
            self.owner = source
        return bool(ok), self.angle, self.last_error

    def _arm_idle_detach_locked(self, now: Optional[float] = None) -> None:
        if self.idle_detach_s > 0.0 and self.output_active:
            t = time.monotonic() if now is None else now
            self._detach_at = t + self.idle_detach_s
            self._ensure_worker_locked()
            self._cond.notify_all()

    # ---- single 50Hz monotonic-deadline motion loop ----------------
    def _motion_loop(self) -> None:
        while True:
            with self._lock:
                if self._worker_stop:
                    return

                if self._motion_kind == "trajectory":
                    seq = self._motion_seq
                    steps = list(self._traj_steps)
                    meta = dict(self._traj_meta)
                    self._motion_kind = "idle"
                    self._traj_steps = []
                elif self._motion_kind == "glide":
                    seq = self._motion_seq
                    steps = None
                    meta = dict(self._glide_meta)
                else:
                    # Idle: check if hardware PWM should auto-detach to eliminate electrical buzz.
                    now = time.monotonic()
                    if self.idle_detach_s > 0.0 and self.output_active and self._detach_at > 0.0:
                        rem = self._detach_at - now
                        if rem <= 0.005:
                            try:
                                self._tt.stop_output()
                                self.output_active = False
                                self._detach_at = 0.0
                                self.auto_detach_count += 1
                            except Exception as exc:
                                self.last_error = str(exc)
                                self._detach_at = 0.0
                            continue
                        self._cond.wait(timeout=rem)
                    else:
                        self._cond.wait(timeout=1.0)
                    continue

            if steps is not None:
                self._execute_trajectory(seq, steps, meta)
            else:
                self._execute_glide(seq, meta)

    def _execute_trajectory(
        self,
        seq: int,
        steps: List[Tuple[float, float]],
        meta: dict[str, Any],
    ) -> None:
        source = meta.get("source")
        force = bool(meta.get("force", False))
        reason = str(meta.get("reason") or "trajectory")
        actor = str(meta.get("actor") or source or "agent")
        start_angle = float(meta.get("start_angle", self.angle))
        preempt_tail_s = float(meta.get("preempt_tail_s", 0.25))
        owner_before = str(meta.get("owner_before", self.owner))

        deadline = time.monotonic()
        last_ok = True
        last_err: Optional[str] = None
        completed = True
        last_written: Optional[float] = None

        for idx, (ang, delay) in enumerate(steps):
            with self._lock:
                if self._worker_stop or self._motion_seq != seq or self._blocked():
                    completed = False
                    break
                is_last = idx == len(steps) - 1
                # Skip sub-0.12 deg redundant writes except on first/last frame.
                if last_written is None or is_last or abs(ang - last_written) >= 0.12:
                    ok, applied, err = self._write_hw_locked(ang, source=source, force=force)
                    last_ok, last_err = ok, err
                    if ok:
                        last_written = applied
                    else:
                        completed = False
                        break

                if delay > 0.0:
                    deadline += float(delay)
                    now = time.monotonic()
                    if deadline < now - 0.06:
                        deadline = now
                    rem = deadline - now
                    if rem > 0.0:
                        self._cond.wait(timeout=rem)
                        if self._worker_stop or self._motion_seq != seq:
                            completed = False
                            break

        notify_idle = False
        with self._lock:
            if self._motion_seq == seq:
                self._is_moving = False
                self._traj_preempt_active = False
                if force:
                    self._preempt_auto_until = max(
                        self._preempt_auto_until,
                        time.monotonic() + max(0.0, preempt_tail_s),
                    )
                self.target_angle = self.angle
                self._arm_idle_detach_locked()
                notify_idle = True
                if completed or not last_ok:
                    self._record_trace(
                        source=source or "agent",
                        actor=actor,
                        reason=f"{reason}:done" if last_ok else f"{reason}:error",
                        from_angle=start_angle,
                        requested_angle=float(steps[-1][0]) if steps else self.angle,
                        applied_angle=self.angle,
                        ok=bool(last_ok),
                        error=last_err,
                        owner_before=owner_before,
                        owner_after=self.owner,
                        force=force,
                    )
        if notify_idle:
            self._notify_motion(False, 0.0)

    def _execute_glide(self, seq: int, meta: dict[str, Any]) -> None:
        source = meta.get("source")
        force = bool(meta.get("force", False))
        reason = str(meta.get("reason") or "glide")
        actor = str(meta.get("actor") or source or "servo")
        start_angle = float(meta.get("start_angle", self.angle))
        owner_before = str(meta.get("owner_before", self.owner))

        dt = DEFAULT_FRAME_DT_S
        deadline = time.monotonic()
        last_ok = True
        last_err: Optional[str] = None
        final_target = start_angle

        while True:
            with self._lock:
                if self._worker_stop or self._motion_seq != seq or self._motion_kind != "glide":
                    return
                if self._blocked():
                    self._motion_kind = "idle"
                    self._is_moving = False
                    self._glide_vel_dps = 0.0
                    break
                target = self._glide_target
                if target is None:
                    self._motion_kind = "idle"
                    self._is_moving = False
                    self._glide_vel_dps = 0.0
                    break
                final_target = float(target)
                cur = float(self.angle)
                err = final_target - cur
                abs_err = abs(err)
                max_speed = max(12.0, float(self._glide_speed_dps))

                if abs_err <= 0.18:
                    ok, _, hw_err = self._write_hw_locked(final_target, source=source, force=force)
                    last_ok, last_err = ok, hw_err
                    self._motion_kind = "idle"
                    self._is_moving = False
                    self._glide_vel_dps = 0.0
                    self.target_angle = self.angle
                    self._arm_idle_detach_locked()
                    if abs(self.angle - start_angle) >= 1.5 or not ok:
                        self._record_trace(
                            source=source or "unknown",
                            actor=actor,
                            reason=reason,
                            from_angle=start_angle,
                            requested_angle=final_target,
                            applied_angle=self.angle,
                            ok=bool(ok),
                            error=hw_err,
                            owner_before=owner_before,
                            owner_after=self.owner,
                            force=force,
                        )
                    break

                # Smooth acceleration-limited + proportional braking profile (no stall-current slam, no overshoot)
                # Braking speed v_brake = sqrt(2 * a * dist) keeps landing silky on MG996R.
                brake_speed = math.sqrt(2.0 * DEFAULT_GLIDE_ACCEL_DPS2 * abs_err)
                desired_speed = min(max_speed, max(10.0, brake_speed))
                cur_speed = abs(self._glide_vel_dps)
                if cur_speed < desired_speed:
                    next_speed = min(desired_speed, cur_speed + DEFAULT_GLIDE_ACCEL_DPS2 * dt)
                else:
                    next_speed = desired_speed
                step = min(abs_err, max(0.18, next_speed * dt))
                direction = 1.0 if err > 0 else -1.0
                self._glide_vel_dps = direction * (step / dt)
                next_angle = round(cur + direction * step, 2)

                ok, _, hw_err = self._write_hw_locked(next_angle, source=source, force=force)
                last_ok, last_err = ok, hw_err
                if not ok:
                    self._motion_kind = "idle"
                    self._is_moving = False
                    self._glide_vel_dps = 0.0
                    break

                deadline += dt
                now = time.monotonic()
                if deadline < now - 0.06:
                    deadline = now
                rem = deadline - now
                if rem > 0.0:
                    self._cond.wait(timeout=rem)

        self._notify_motion(False, 0.0)

    # ---- motion APIs -----------------------------------------------
    def set_angle(
        self,
        angle: float,
        source: Optional[str] = None,
        force: bool = False,
        reason: str = "",
        actor: str = "",
        trace: bool = True,
    ) -> dict:
        with self._lock:
            src_label = source or "unknown"
            actor_label = actor or src_label
            from_angle = float(self.angle)
            owner_before = self.owner
            req_angle = float(angle)

            denied = self._check_access_locked(
                source=source, force=force, req_angle=req_angle, reason=reason, actor=actor_label,
            )
            if denied is not None:
                return denied

            # Cancel any running trajectory/glide cleanly when caller writes directly.
            self._motion_seq += 1
            self._motion_kind = "idle"
            self._is_moving = False
            self._traj_preempt_active = False
            self._glide_vel_dps = 0.0

            target = round(max(float(self.min_angle), min(float(self.max_angle), req_angle)), 2)
            ok, applied, err = self._write_hw_locked(target, source=source, force=force)
            if not ok:
                if trace:
                    self._record_trace(
                        source=src_label, actor=actor_label, reason=reason,
                        from_angle=from_angle, requested_angle=req_angle, applied_angle=from_angle,
                        ok=False, error=err, owner_before=owner_before, owner_after=self.owner, force=force,
                    )
                return {"ok": False, "error": err, "angle": self.angle}

            self.target_angle = applied
            self._arm_idle_detach_locked()

            # Coalesce high-frequency sub-degree auto face-follow ticks so trace stays readable.
            should_trace = trace and not (
                src_label == OWNER_AUTO and abs(self.angle - from_angle) < 1.5 and ok
            )
            if should_trace:
                self._record_trace(
                    source=src_label, actor=actor_label, reason=reason or f"set_angle({target}°)",
                    from_angle=from_angle, requested_angle=req_angle, applied_angle=self.angle,
                    ok=bool(ok), error=self.last_error, owner_before=owner_before, owner_after=self.owner, force=force,
                )
            return {
                "ok": bool(ok),
                "from_angle": from_angle,
                "requested_angle": req_angle,
                "angle": self.angle,
                "clamped": abs(target - req_angle) > 0.01,
                "error": self.last_error,
            }

    def glide_to(
        self,
        angle: float,
        *,
        source: Optional[str] = None,
        force: bool = False,
        max_speed_deg_s: float = DEFAULT_GLIDE_SPEED_DPS,
        reason: str = "",
        actor: str = "",
    ) -> dict:
        """Smoothly glide to `angle` on the 50Hz motion thread (no instant stall-current slam)."""
        notify_est: Optional[float] = None
        with self._lock:
            src_label = source or "unknown"
            actor_label = actor or src_label
            from_angle = float(self.angle)
            owner_before = self.owner
            req_angle = float(angle)

            denied = self._check_access_locked(
                source=source, force=force, req_angle=req_angle, reason=reason, actor=actor_label,
            )
            if denied is not None:
                return denied

            target = round(max(float(self.min_angle), min(float(self.max_angle), req_angle)), 2)
            # Update ownership immediately for caller consistency.
            if source and not (force and self.owner == OWNER_AUTO and source == "agent"):
                self.owner = source

            if abs(target - from_angle) <= 0.18:
                self.target_angle = target
                return {
                    "ok": True,
                    "from_angle": from_angle,
                    "requested_angle": req_angle,
                    "angle": self.angle,
                    "target_angle": target,
                    "clamped": abs(target - req_angle) > 0.01,
                    "error": None,
                }

            already_gliding_same = (
                self._motion_kind == "glide"
                and self._glide_meta.get("source") == source
                and not self._traj_preempt_active
            )
            self.target_angle = target
            self._glide_target = target
            self._glide_speed_dps = max(12.0, float(max_speed_deg_s))
            self._detach_at = 0.0

            if not already_gliding_same:
                self._motion_seq += 1
                self._motion_kind = "glide"
                self._traj_preempt_active = False
                self._glide_vel_dps = 0.0
                self._glide_meta = {
                    "source": source,
                    "force": force,
                    "reason": reason or f"glide({target}°)",
                    "actor": actor_label,
                    "start_angle": from_angle,
                    "owner_before": owner_before,
                }
            else:
                self._glide_meta["reason"] = reason or self._glide_meta.get("reason", "glide")
                self._glide_meta["force"] = force

            self._is_moving = True
            self._ensure_worker_locked()
            self._cond.notify_all()
            notify_est = abs(target - from_angle) / max(15.0, float(max_speed_deg_s)) + 0.25

        if notify_est is not None:
            self._notify_motion(True, notify_est)
        return {
            "ok": True,
            "from_angle": from_angle,
            "requested_angle": req_angle,
            "angle": target,
            "target_angle": target,
            "clamped": abs(target - req_angle) > 0.01,
            "error": None,
        }

    def run_trajectory(
        self,
        steps: Sequence[Tuple[float, float]],
        *,
        source: str = "agent",
        force: bool = False,
        reason: str = "director_choreo",
        actor: str = "character_director",
        preempt_tail_s: float = 0.25,
    ) -> dict:
        """Execute a pre-sampled 50Hz trajectory cleanly on the single motion thread."""
        step_list = [(round(max(float(self.min_angle), min(float(self.max_angle), float(a))), 2), max(0.0, float(d))) for a, d in steps]
        if not step_list:
            return {"ok": True, "angle": self.angle, "steps": 0}

        total_dur = sum(d for _, d in step_list)
        with self._lock:
            from_angle = float(self.angle)
            owner_before = self.owner
            final_angle = float(step_list[-1][0])
            denied = self._check_access_locked(
                source=source, force=force, req_angle=final_angle, reason=reason, actor=actor,
            )
            if denied is not None:
                return denied

            self._motion_seq += 1
            self._motion_kind = "trajectory"
            self._traj_steps = step_list
            self._glide_target = None
            self._glide_vel_dps = 0.0
            self._detach_at = 0.0
            self._is_moving = True
            self._traj_preempt_active = bool(force)
            if force:
                self._preempt_auto_until = max(
                    self._preempt_auto_until,
                    time.monotonic() + total_dur + max(0.0, float(preempt_tail_s)),
                )
            self._traj_meta = {
                "source": source,
                "force": force,
                "reason": reason,
                "actor": actor,
                "start_angle": from_angle,
                "owner_before": owner_before,
                "preempt_tail_s": preempt_tail_s,
            }
            self.target_angle = final_angle
            self._record_trace(
                source=source,
                actor=actor,
                reason=f"{reason}:start({len(step_list)}f)",
                from_angle=from_angle,
                requested_angle=final_angle,
                applied_angle=from_angle,
                ok=True,
                error=None,
                owner_before=owner_before,
                owner_after=self.owner,
                force=force,
            )
            self._ensure_worker_locked()
            self._cond.notify_all()

        self._notify_motion(True, total_dur + self.idle_detach_s)
        return {"ok": True, "angle": self.angle, "target_angle": final_angle, "steps": len(step_list)}

    def move_relative(
        self,
        delta_deg: float,
        source: Optional[str] = None,
        force: bool = False,
        reason: str = "",
        actor: str = "",
        smooth: bool = False,
    ) -> dict:
        with self._lock:
            base = float(self.target_angle) if (smooth and self._motion_kind == "glide") else float(self.angle)
            target = base + float(delta_deg)
            if smooth:
                return self.glide_to(
                    target,
                    source=source,
                    force=force,
                    reason=reason or f"relative({delta_deg:+.1f}°)",
                    actor=actor,
                )
            return self.set_angle(
                target,
                source=source,
                force=force,
                reason=reason or f"relative({delta_deg:+.1f}°)",
                actor=actor,
            )

    def center(
        self,
        source: Optional[str] = None,
        force: bool = False,
        reason: str = "center",
        actor: str = "",
        smooth: bool = False,
    ) -> dict:
        if smooth:
            return self.glide_to(CENTER_ANGLE, source=source, force=force, reason=reason, actor=actor)
        return self.set_angle(CENTER_ANGLE, source=source, force=force, reason=reason, actor=actor)

    def stop_output(self) -> dict:
        with self._lock:
            self._motion_seq += 1
            self._motion_kind = "idle"
            self._is_moving = False
            self._traj_preempt_active = False
            self._glide_target = None
            self._glide_vel_dps = 0.0
            self._detach_at = 0.0
            try:
                self._tt.stop_output()
                self.output_active = False
                self.last_error = None
                self._cond.notify_all()
                return {"ok": True, "angle": self.angle}
            except Exception as exc:
                self.last_error = str(exc)
                return {"ok": False, "error": self.last_error, "angle": self.angle}

    def manual_command(self, payload: dict) -> tuple:
        """Compatibility entry point for /api/servo/manual (uses smooth 50Hz glide)."""
        with self._lock:
            if not isinstance(payload, dict):
                return 400, {"ok": False, "error": "Invalid command"}
            action = payload.get("action")
            angle = payload.get("angle")

            if action == "angle":
                if type(angle) is not int or not self.min_angle <= angle <= self.max_angle:
                    return 400, {
                        "ok": False,
                        "error": f"Angle must be an integer from {self.min_angle} to {self.max_angle}",
                    }
            elif action not in ("left", "right", "center", "stop"):
                return 400, {"ok": False, "error": "Unsupported command"}

            if action == "stop":
                result = self.stop_output()
                return 200, {"ok": result["ok"], "status": self.status()}

            base = float(self.target_angle) if self._motion_kind == "glide" else float(self.angle)
            if action == "angle":
                result = self.glide_to(angle, source=OWNER_MANUAL, reason=f"manual_angle({angle}°)")
            elif action == "left":
                result = self.glide_to(base + 15, source=OWNER_MANUAL, reason="manual_left")
            elif action == "right":
                result = self.glide_to(base - 15, source=OWNER_MANUAL, reason="manual_right")
            else:
                result = self.center(source=OWNER_MANUAL, smooth=True, reason="manual_center")

            return (200 if result["ok"] else 503), {
                "ok": result["ok"],
                "status": self.status(),
                "error": result.get("error"),
            }

    def status(self) -> dict:
        with self._lock:
            try:
                tt = self._tt.status()
                backend = {
                    "connected": bool(tt.connected),
                    "interface_available": bool(tt.interface_available),
                    "output_active": bool(tt.output_active),
                    "backend": tt.backend,
                    "feedback_available": bool(tt.feedback_available),
                    "error": tt.error,
                }
            except Exception as exc:
                backend = {"error": str(exc)}
            return {
                "owner": self.owner,
                "angle": self.angle,
                "target_angle": self.target_angle,
                "min_angle": self.min_angle,
                "max_angle": self.max_angle,
                "commands": self.commands,
                "rejected": self.rejected,
                "last_error": self.last_error,
                "output_active": self.output_active,
                "is_moving": self._is_moving,
                "idle_detach_s": self.idle_detach_s,
                "auto_detach_count": self.auto_detach_count,
                "feedback_available": False,
                "last_command_age_ms": (
                    round((time.monotonic() - self.last_command_at) * 1000)
                    if self.last_command_at
                    else None
                ),
                "recent_trace": list(self._trace)[-12:],
                "backend": backend,
            }

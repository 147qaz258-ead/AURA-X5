"""ServoController: the single owner of the pan servo PWM channel.

Every path in AURA-X5 (web manual control, face-follow loop, agent gestures)
must go through this object. It wraps the already commissioned
TurntableController/NativePWMBackend and arbitrates between manual and
automatic control so two callers can never fight over board pin 32.

The servo has no position feedback: `angle` is the last commanded target only.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime
import threading
import time
from typing import Any, Callable, Optional

MIN_ANGLE = 30
MAX_ANGLE = 150
CENTER_ANGLE = 90

OWNER_NONE = "none"
OWNER_MANUAL = "manual"
OWNER_AUTO = "auto"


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
    ) -> None:
        self._tt = turntable
        self._blocked = blocked or (lambda: False)
        self._on_trace = on_trace
        self._lock = threading.RLock()
        self.min_angle = min_angle
        self.max_angle = max_angle
        self.owner = OWNER_NONE
        self.angle = CENTER_ANGLE
        self.last_command_at = 0.0
        self.commands = 0
        self.rejected = 0
        self.last_error: Optional[str] = None
        self.output_active = False
        self._preempt_auto_until = 0.0
        self._trace_seq = 0
        self._trace: deque[dict[str, Any]] = deque(maxlen=120)

    def set_trace_callback(self, cb: Optional[Callable[[dict[str, Any]], None]]) -> None:
        with self._lock:
            self._on_trace = cb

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
            return t < self._preempt_auto_until

    @property
    def available(self) -> bool:
        try:
            return bool(self._tt.is_connected)
        except Exception:
            return False

    # ---- motion ----------------------------------------------------
    def set_angle(
        self,
        angle: float,
        source: Optional[str] = None,
        force: bool = False,
        reason: str = "",
        actor: str = "",
    ) -> dict:
        with self._lock:
            src_label = source or "unknown"
            actor_label = actor or src_label
            from_angle = float(self.angle)
            owner_before = self.owner
            req_angle = float(angle)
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

            target = round(max(float(self.min_angle), min(float(self.max_angle), req_angle)), 2)
            try:
                applied = self._tt.set_angle(target)
                ok = self._tt.status().command_accepted is True
                self.last_error = self._tt.status().error
            except Exception as exc:
                self.rejected += 1
                self.last_error = str(exc)
                self._record_trace(
                    source=src_label, actor=actor_label, reason=reason,
                    from_angle=from_angle, requested_angle=req_angle, applied_angle=from_angle,
                    ok=False, error=self.last_error, owner_before=owner_before, owner_after=self.owner, force=force,
                )
                return {"ok": False, "error": self.last_error, "angle": self.angle}

            self.angle = round(float(applied), 2) if isinstance(applied, (int, float)) else target
            self.commands += 1
            self.last_command_at = time.monotonic()
            self.output_active = True
            # Preserve OWNER_AUTO when an agent gesture briefly preempts the servo.
            if source and not (force and self.owner == OWNER_AUTO and source == "agent"):
                self.owner = source
            # Coalesce high-frequency sub-degree auto face-follow ticks so trace stays readable.
            should_trace = not (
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

    def move_relative(
        self,
        delta_deg: float,
        source: Optional[str] = None,
        force: bool = False,
        reason: str = "",
        actor: str = "",
    ) -> dict:
        with self._lock:
            target = float(self.angle) + float(delta_deg)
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
    ) -> dict:
        return self.set_angle(CENTER_ANGLE, source=source, force=force, reason=reason, actor=actor)

    def stop_output(self) -> dict:
        with self._lock:
            try:
                self._tt.stop_output()
                self.output_active = False
                self.last_error = None
                return {"ok": True, "angle": self.angle}
            except Exception as exc:
                self.last_error = str(exc)
                return {"ok": False, "error": self.last_error, "angle": self.angle}

    def manual_command(self, payload: dict) -> tuple:
        """Compatibility entry point for /api/servo/manual."""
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

            if action == "angle":
                result = self.set_angle(angle, source=OWNER_MANUAL)
            elif action == "left":
                result = self.set_angle(self.angle + 15, source=OWNER_MANUAL)
            elif action == "right":
                result = self.set_angle(self.angle - 15, source=OWNER_MANUAL)
            else:
                result = self.center(source=OWNER_MANUAL)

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
                "min_angle": self.min_angle,
                "max_angle": self.max_angle,
                "commands": self.commands,
                "rejected": self.rejected,
                "last_error": self.last_error,
                "output_active": self.output_active,
                "feedback_available": False,
                "last_command_age_ms": (
                    round((time.monotonic() - self.last_command_at) * 1000)
                    if self.last_command_at
                    else None
                ),
                "recent_trace": list(self._trace)[-12:],
                "backend": backend,
            }

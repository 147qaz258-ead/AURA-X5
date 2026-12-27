"""CameraController: the single owner of the AURA-X5 camera lifecycle and usage.

Mirrors ServoController's single-owner arbitration & white-box audit design:
  - Every camera open, close, frame capture, face-follow activation, orientation
    change, and policy switch passes through this controller.
  - Default policy is `agent_only`: the camera stays in low-power standby until
    the Agent (or an explicit temporary preview) wakes it, and returns to sleep
    once the observation/follow finishes.
  - Hard safety gates (`privacy_shield` / `kill_latched`) unconditionally shut
    down the camera stream and block all requests until cleared.
  - Every action is recorded in a thread-safe ring buffer and forwarded to
    `AgentEventStream` via `on_trace` for full user transparency.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime
import threading
import time
from typing import Any, Callable, Optional

POLICY_AGENT_ONLY = "agent_only"
POLICY_ALWAYS_ON = "always_on"
VALID_POLICIES = (POLICY_AGENT_ONLY, POLICY_ALWAYS_ON)

OWNER_NONE = "none"
OWNER_AGENT = "agent"
OWNER_MANUAL = "manual"


class CameraController:
    """Single owner & policy gatekeeper for FaceFollowService + CameraManager."""

    def __init__(
        self,
        follow_service: Any,
        *,
        policy: str = POLICY_AGENT_ONLY,
        blocked: Optional[Callable[[], bool]] = None,
        on_trace: Optional[Callable[[dict[str, Any]], None]] = None,
    ) -> None:
        self._follow = follow_service
        self._blocked = blocked or (lambda: False)
        self._on_trace = on_trace
        self._lock = threading.RLock()

        self.policy: str = policy if policy in VALID_POLICIES else POLICY_AGENT_ONLY
        self.owner: str = OWNER_NONE
        self._active: bool = False
        self._auto_sleep_at: Optional[float] = None
        self.last_actor: str = ""
        self.last_reason: str = ""
        self.last_action_at: float = 0.0
        self.last_error: Optional[str] = None
        self.opens: int = 0
        self.captures: int = 0
        self.rejected: int = 0
        self._trace_seq: int = 0
        self._trace: deque[dict[str, Any]] = deque(maxlen=120)

    def set_trace_callback(self, cb: Optional[Callable[[dict[str, Any]], None]]) -> None:
        with self._lock:
            self._on_trace = cb

    def _record_trace(
        self,
        *,
        action: str,
        actor: str,
        reason: str,
        ok: bool,
        error: Optional[str] = None,
        owner_before: str,
        owner_after: str,
        extra: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        self._trace_seq += 1
        entry: dict[str, Any] = {
            "seq": self._trace_seq,
            "ts": round(time.time(), 3),
            "time": datetime.now().strftime("%H:%M:%S.%f")[:-3],
            "action": action,
            "actor": actor or "unknown",
            "reason": reason or action,
            "ok": bool(ok),
            "error": error,
            "policy": self.policy,
            "owner_before": owner_before,
            "owner_after": owner_after,
            "power_state": self.power_state(),
        }
        if extra:
            entry.update(extra)
        self._trace.append(entry)
        cb = self._on_trace
        if cb is not None:
            try:
                cb(entry)
            except Exception:
                pass
        return entry

    def recent_trace(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._trace)[-max(1, min(120, int(limit))) :]

    def is_blocked(self) -> bool:
        try:
            return bool(self._blocked())
        except Exception:
            return False

    def is_streaming(self) -> bool:
        try:
            cam_st = self._follow.camera.status()
            return bool(cam_st.get("streaming"))
        except Exception:
            return False

    def power_state(self) -> str:
        if self.is_blocked():
            return "blocked"
        if self.is_streaming():
            return "streaming"
        if self._active:
            return "waking"
        return "standby"

    # ---- safety & lifecycle ticks ----------------------------------
    def enforce_safety(self, reason: str = "privacy_or_kill_switch") -> bool:
        """Immediately shut down camera & face-follow if privacy shield or kill switch is active."""
        if not self.is_blocked():
            return False
        with self._lock:
            was_running = self._active or self.is_streaming() or getattr(self._follow, "mode", "idle") == "auto"
            owner_before = self.owner
            self._auto_sleep_at = None
            self._active = False
            self.owner = OWNER_NONE
            if getattr(self._follow, "mode", "idle") == "auto":
                self._follow.set_mode("idle")
            if was_running:
                self._follow.stop()
                self.last_actor = "safety_gate"
                self.last_reason = reason
                self.last_action_at = time.monotonic()
                self._record_trace(
                    action="safety_shutdown",
                    actor="safety_gate",
                    reason=reason,
                    ok=True,
                    owner_before=owner_before,
                    owner_after=self.owner,
                )
        return True

    def tick(self, now: Optional[float] = None) -> None:
        """Periodic maintenance: enforce safety gates and expire temporary wake leases."""
        if self.enforce_safety():
            return
        t = time.monotonic() if now is None else now
        with self._lock:
            if (
                self._active
                and self._auto_sleep_at is not None
                and t >= self._auto_sleep_at
                and self.policy == POLICY_AGENT_ONLY
                and getattr(self._follow, "mode", "idle") != "auto"
            ):
                self._auto_sleep_at = None
                self.close(actor="camera_lease", reason="临时唤醒到期，自动休眠省电")

    # ---- policy ----------------------------------------------------
    def set_policy(self, policy: str, *, actor: str = "console", reason: str = "") -> dict[str, Any]:
        norm = str(policy or "").strip().lower()
        if norm not in VALID_POLICIES:
            return {"ok": False, "error": f"invalid_camera_policy:{norm}"}
        with self._lock:
            owner_before = self.owner
            prev = self.policy
            self.policy = norm
            self.last_actor = actor
            self.last_reason = reason or f"切换摄像头策略为 {norm}"
            self.last_action_at = time.monotonic()
            if norm == POLICY_ALWAYS_ON:
                self._auto_sleep_at = None
                if not self.is_blocked():
                    self._follow.start()
                    self._active = True
                    if self.owner == OWNER_NONE:
                        self.owner = OWNER_AGENT
            else:
                # Entering agent_only: if not actively tracking a face, sleep immediately to save CPU & protect privacy.
                if getattr(self._follow, "mode", "idle") != "auto" and self._active:
                    self._follow.stop()
                    self._active = False
                    self.owner = OWNER_NONE
                    self._auto_sleep_at = None
            self._record_trace(
                action="policy",
                actor=actor,
                reason=self.last_reason,
                ok=True,
                owner_before=owner_before,
                owner_after=self.owner,
                extra={"policy_before": prev, "policy_after": norm},
            )
            return {"ok": True, "policy": self.policy, "status": self.status()}

    # ---- open / close / follow / capture ---------------------------
    def open(
        self,
        *,
        actor: str = "orchestrator",
        reason: str = "agent_open_camera",
        owner: str = OWNER_AGENT,
        duration_s: Optional[float] = None,
        wait_frame_s: float = 0.0,
    ) -> dict[str, Any]:
        with self._lock:
            owner_before = self.owner
            if self.is_blocked():
                self.rejected += 1
                self.last_error = "blocked_by_privacy_or_kill"
                self._record_trace(
                    action="open",
                    actor=actor,
                    reason=reason,
                    ok=False,
                    error=self.last_error,
                    owner_before=owner_before,
                    owner_after=self.owner,
                )
                return {"ok": False, "error": self.last_error, "status": self.status()}

            already_streaming = self.is_streaming()
            self._follow.start()
            self._active = True
            self.owner = owner or OWNER_AGENT
            self.opens += 1
            self.last_actor = actor
            self.last_reason = reason
            self.last_action_at = time.monotonic()
            self.last_error = None
            if duration_s is not None and float(duration_s) > 0:
                self._auto_sleep_at = time.monotonic() + max(3.0, min(3600.0, float(duration_s)))
            elif self.policy == POLICY_ALWAYS_ON:
                self._auto_sleep_at = None
            else:
                self._auto_sleep_at = None

        frame_ready = already_streaming
        if not frame_ready and wait_frame_s > 0:
            deadline = time.monotonic() + min(8.0, float(wait_frame_s))
            while time.monotonic() < deadline:
                if self.is_blocked():
                    self.enforce_safety()
                    return {"ok": False, "error": "blocked_by_privacy_or_kill", "status": self.status()}
                jpg = self._follow.camera.get_raw_jpeg() if hasattr(self._follow, "camera") else b""
                if jpg:
                    frame_ready = True
                    break
                time.sleep(0.08)

        with self._lock:
            self._record_trace(
                action="open",
                actor=actor,
                reason=reason,
                ok=True,
                owner_before=owner_before,
                owner_after=self.owner,
                extra={
                    "duration_s": float(duration_s) if duration_s else None,
                    "frame_ready": frame_ready,
                },
            )
            return {"ok": True, "frame_ready": frame_ready, "status": self.status()}

    def close(
        self,
        *,
        actor: str = "orchestrator",
        reason: str = "agent_close_camera",
    ) -> dict[str, Any]:
        with self._lock:
            owner_before = self.owner
            if getattr(self._follow, "mode", "idle") == "auto":
                self._follow.set_mode("idle")
            self._follow.stop()
            self._active = False
            self._auto_sleep_at = None
            self.owner = OWNER_NONE
            self.last_actor = actor
            self.last_reason = reason
            self.last_action_at = time.monotonic()
            self.last_error = None
            self._record_trace(
                action="close",
                actor=actor,
                reason=reason,
                ok=True,
                owner_before=owner_before,
                owner_after=self.owner,
            )
            return {"ok": True, "status": self.status()}

    def set_follow(
        self,
        enabled: bool,
        *,
        actor: str = "orchestrator",
        reason: str = "",
        close_when_idle: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            owner_before = self.owner
            if enabled and self.is_blocked():
                self.rejected += 1
                self.last_error = "blocked_by_privacy_or_kill"
                self._record_trace(
                    action="start_follow",
                    actor=actor,
                    reason=reason or "开启人脸跟随",
                    ok=False,
                    error=self.last_error,
                    owner_before=owner_before,
                    owner_after=self.owner,
                )
                return {"ok": False, "error": self.last_error, "status": self.status()}

            if enabled:
                if not self._active:
                    self._follow.start()
                    self._active = True
                self.owner = OWNER_AGENT
                self._auto_sleep_at = None
                reply = self._follow.set_mode("auto")
            else:
                reply = self._follow.set_mode("idle")
                if close_when_idle and self.policy == POLICY_AGENT_ONLY:
                    self._follow.stop()
                    self._active = False
                    self.owner = OWNER_NONE
                    self._auto_sleep_at = None

            self.last_actor = actor
            self.last_reason = reason or ("开启视觉人脸跟随" if enabled else "停止视觉人脸跟随")
            self.last_action_at = time.monotonic()
            self._record_trace(
                action="start_follow" if enabled else "stop_follow",
                actor=actor,
                reason=self.last_reason,
                ok=bool(reply.get("ok", True)),
                error=reply.get("error"),
                owner_before=owner_before,
                owner_after=self.owner,
            )
            return {**reply, "camera_control": self.status()}

    def capture_frame(
        self,
        *,
        actor: str = "orchestrator",
        reason: str = "agent_camera_look",
        auto_wake: bool = True,
        auto_sleep_after: bool = True,
        wait_frame_s: float = 3.5,
    ) -> dict[str, Any]:
        """Acquire a fresh JPEG frame under Agent ownership (auto-waking and auto-sleeping if policy allows)."""
        t0 = time.perf_counter()
        if self.is_blocked():
            with self._lock:
                self.rejected += 1
                self.last_error = "blocked_by_privacy_or_kill"
                self._record_trace(
                    action="capture",
                    actor=actor,
                    reason=reason,
                    ok=False,
                    error=self.last_error,
                    owner_before=self.owner,
                    owner_after=self.owner,
                )
            return {"ok": False, "error": "blocked_by_privacy_or_kill"}

        woke_temporarily = False
        with self._lock:
            owner_before = self.owner
            was_active = self._active or self.is_streaming()
        if not was_active:
            if not auto_wake:
                return {"ok": False, "error": "camera_sleeping"}
            open_res = self.open(
                actor=actor,
                reason=f"按需唤醒抓拍: {reason}",
                owner=OWNER_AGENT,
                wait_frame_s=wait_frame_s,
            )
            if not open_res.get("ok"):
                return open_res
            woke_temporarily = True

        jpeg = self._follow.camera.get_jpeg() or self._follow.camera.get_raw_jpeg() if hasattr(self._follow, "camera") else b""
        if not jpeg and wait_frame_s > 0:
            deadline = time.monotonic() + min(6.0, float(wait_frame_s))
            while time.monotonic() < deadline:
                if self.is_blocked():
                    self.enforce_safety()
                    return {"ok": False, "error": "blocked_by_privacy_or_kill"}
                jpeg = self._follow.camera.get_jpeg() or self._follow.camera.get_raw_jpeg()
                if jpeg:
                    break
                time.sleep(0.08)

        slept_after = False
        should_sleep = (
            woke_temporarily
            and auto_sleep_after
            and self.policy == POLICY_AGENT_ONLY
            and getattr(self._follow, "mode", "idle") != "auto"
        )
        if should_sleep:
            self.close(actor=actor, reason=f"完成观察后自动休眠: {reason}")
            slept_after = True

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        with self._lock:
            if not jpeg:
                self.last_error = "camera_frame_unavailable"
                self._record_trace(
                    action="capture",
                    actor=actor,
                    reason=reason,
                    ok=False,
                    error=self.last_error,
                    owner_before=owner_before,
                    owner_after=self.owner,
                    extra={"woke_temporarily": woke_temporarily, "slept_after": slept_after, "latency_ms": latency_ms},
                )
                return {"ok": False, "error": "camera_frame_unavailable", "woke_temporarily": woke_temporarily, "slept_after": slept_after}

            self.captures += 1
            self.last_actor = actor
            self.last_reason = reason
            self.last_action_at = time.monotonic()
            self.last_error = None
            cam_st = self._follow.camera.status() if hasattr(self._follow, "camera") else {}
            self._record_trace(
                action="capture",
                actor=actor,
                reason=reason,
                ok=True,
                owner_before=owner_before,
                owner_after=self.owner,
                extra={
                    "bytes": len(jpeg),
                    "width": cam_st.get("width", 0),
                    "height": cam_st.get("height", 0),
                    "woke_temporarily": woke_temporarily,
                    "slept_after": slept_after,
                    "latency_ms": latency_ms,
                },
            )
            return {
                "ok": True,
                "jpeg": jpeg,
                "bytes": len(jpeg),
                "width": cam_st.get("width", 0),
                "height": cam_st.get("height", 0),
                "woke_temporarily": woke_temporarily,
                "slept_after": slept_after,
                "latency_ms": latency_ms,
            }

    def status(self) -> dict[str, Any]:
        with self._lock:
            rem = None
            if self._auto_sleep_at is not None and self._active:
                rem = max(0, int(round(self._auto_sleep_at - time.monotonic())))
            return {
                "policy": self.policy,
                "owner": self.owner,
                "active": self._active,
                "streaming": self.is_streaming(),
                "power_state": self.power_state(),
                "blocked": self.is_blocked(),
                "follow_mode": getattr(self._follow, "mode", "idle"),
                "auto_sleep_remaining_s": rem,
                "last_actor": self.last_actor,
                "last_reason": self.last_reason,
                "last_error": self.last_error,
                "opens": self.opens,
                "captures": self.captures,
                "rejected": self.rejected,
            }

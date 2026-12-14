"""DirectionCalibrator: measure which way the head actually turns.

The servo has no feedback and the camera mount direction is unknown, so the
controller's left/right convention must be measured, not guessed. This routine
uses the user's own face as the reference: it holds the head still, samples the
face centre, nudges the servo by a known angle, samples again, and derives the
sign from how the face moved across the frame.

    slope = d(face_cx) / d(angle)

    slope > 0 -> raising the angle moves the image content right, i.e. the head
                 turned left. A face on the right then needs the angle lowered.
    slope < 0 -> raising the angle turns the head right, so a face on the right
                 needs the angle raised.

The controller steps the angle up for a face on the right, therefore:
    invert = slope > 0
"""

from __future__ import annotations

import threading
import time
from typing import Optional

CALIBRATION_STEP_DEG = 6.0
SETTLE_S = 1.6
SAMPLE_FRAMES = 4
SAMPLE_GAP_S = 0.25
LOCK_TIMEOUT_S = 8.0


class DirectionCalibrator:
    def __init__(self, service) -> None:
        self.service = service
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self.state = "idle"          # idle | running | done | failed
        self.detail = ""
        self.slope: Optional[float] = None
        self.invert: Optional[bool] = None
        self.samples_a: list = []
        self.samples_b: list = []

    def status(self) -> dict:
        with self._lock:
            return {
                "state": self.state,
                "detail": self.detail,
                "slope": round(self.slope, 3) if self.slope is not None else None,
                "invert": self.invert,
                "samples_a": list(self.samples_a),
                "samples_b": list(self.samples_b),
                "step_deg": CALIBRATION_STEP_DEG,
            }

    def start(self) -> dict:
        with self._lock:
            if self.state == "running":
                return {"ok": False, "error": "calibration already running"}
            self.state = "running"
            self.detail = "starting"
            self.slope = None
            self.invert = None
            self.samples_a = []
            self.samples_b = []
        self._thread = threading.Thread(target=self._run, daemon=True, name="dir-calib")
        self._thread.start()
        return {"ok": True, "state": self.state}

    # ---- internals -------------------------------------------------
    def _set(self, state: str, detail: str) -> None:
        with self._lock:
            self.state = state
            self.detail = detail

    def _wait_locked(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            t = self.service.tracker.track
            if t is not None and not t.lost and t.hits >= 3:
                return True
            time.sleep(0.1)
        return False

    def _sample(self, frames: int) -> list:
        out = []
        last_seq = -1
        for _ in range(frames * 4):
            f = self.service.camera.get_frame()
            t = self.service.tracker.track
            if f is not None and t is not None and not t.lost and f.seq != last_seq:
                last_seq = f.seq
                out.append(t.cx)
                if len(out) >= frames:
                    break
            time.sleep(SAMPLE_GAP_S)
        return out

    def _run(self) -> None:
        svc = self.service
        try:
            svc.set_mode("manual")
            svc.recenter()
            time.sleep(1.2)

            self._set("running", "waiting for a locked face at centre")
            if not self._wait_locked(LOCK_TIMEOUT_S):
                self._set("failed", "no locked face at centre; sit in front of the camera")
                return

            a = self._sample(SAMPLE_FRAMES)
            with self._lock:
                self.samples_a = a
            if len(a) < 2:
                self._set("failed", "face unstable at centre")
                return

            base = svc.controller.config.center_angle
            target = base + CALIBRATION_STEP_DEG
            self._set("running", f"nudging servo to {target:.0f} deg")
            svc.servo.set_angle(target, source="manual", force=True)
            time.sleep(SETTLE_S)

            if not self._wait_locked(LOCK_TIMEOUT_S):
                svc.servo.set_angle(base, source="manual", force=True)
                self._set("failed", "face lost after the nudge; try again with the head centred")
                return

            b = self._sample(SAMPLE_FRAMES)
            with self._lock:
                self.samples_b = b
            svc.servo.set_angle(base, source="manual", force=True)

            if len(b) < 2:
                self._set("failed", "face unstable after the nudge")
                return

            slope = (sum(b) / len(b) - sum(a) / len(a)) / CALIBRATION_STEP_DEG
            invert = slope > 0
            with self._lock:
                self.slope = slope
                self.invert = invert
            svc.update_config(invert=invert)
            self._set(
                "done",
                f"slope {slope:+.2f} px/deg -> invert={invert} "
                f"(cx {sum(a)/len(a):.0f} -> {sum(b)/len(b):.0f})",
            )
        except Exception as exc:
            try:
                svc.servo.set_angle(svc.controller.config.center_angle, source="manual", force=True)
            except Exception:
                pass
            self._set("failed", f"{type(exc).__name__}: {exc}")

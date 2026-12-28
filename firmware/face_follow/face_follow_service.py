"""FaceFollowService: wires camera -> detector -> tracker -> controller -> servo.

Runs one background loop over real camera frames. Draws the annotated frame
used by the web dashboard (face boxes, centre line, locked-target centre) and
measures real capture/processing/display latency.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Optional

import cv2
import numpy as np

from .camera_manager import CameraManager, ROTATE_CHOICES, transform_image
from .calibration import DirectionCalibrator
from .face_detector import FaceDetector
from .follow_controller import FollowConfig, FollowController
from .servo_controller import OWNER_AUTO, OWNER_MANUAL, ServoController
from .settings import load_settings, save_settings
from .target_tracker import TargetTracker

MODE_AUTO = "auto"
MODE_MANUAL = "manual"
MODE_IDLE = "idle"
PERSISTED_CTRL_KEYS = (
    "invert",
    "sensitivity",
    "deadzone",
    "max_step_deg",
    "gain_deg",
    "recenter_after_s",
)


class FaceFollowService:
    def __init__(
        self,
        servo: ServoController,
        camera: Optional[CameraManager] = None,
        detector: Optional[FaceDetector] = None,
        tracker: Optional[TargetTracker] = None,
        controller: Optional[FollowController] = None,
    ) -> None:
        self.servo = servo
        self.camera = camera or CameraManager()
        self.detector = detector or FaceDetector()
        self.tracker = tracker or TargetTracker()
        self.controller = controller or FollowController()

        # Restore persisted mounting orientation and calibrated controller settings.
        settings = load_settings()
        self.camera.set_orientation(
            rotate=settings.get("rotate", 0),
            tilt_deg=settings.get("tilt_deg", 0.0),
            flip_h=settings.get("flip_h", False),
            zoom=settings.get("zoom", 1.0),
            expand_tilt=settings.get("expand_tilt", True),
        )
        ctrl_restore = {k: settings[k] for k in PERSISTED_CTRL_KEYS if k in settings}
        if ctrl_restore:
            self.controller.update_config(**ctrl_restore)
        if "lost_timeout" in settings:
            try:
                self.tracker.lost_timeout = max(0.5, float(settings["lost_timeout"]))
            except (TypeError, ValueError):
                pass

        self.mode = MODE_IDLE
        self.calibrator = DirectionCalibrator(self)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

        # BPU pose pipeline (optional): runs every Nth frame on the same camera
        # stream. Loads lazily and degrades to disabled if BPU/model missing,
        # so face-follow itself never depends on it.
        # Import style note: hdmi_server runs with sys.path[0]=firmware/ (flat
        # imports like "agent_core"), while tests run from aura_x5 root with
        # the "firmware." package prefix. Support both.
        self.pose_pipeline = None
        self.pose_every_n = 10
        self.pose_servo_enabled = False
        self._pose_seq = 0
        self._pose_last_move_ts = 0.0
        self._pose_moves = 0
        try:
            try:
                from firmware.yolo_pose_pipeline import YoloPosePipeline
            except ImportError:
                from yolo_pose_pipeline import YoloPosePipeline

            self.pose_pipeline = YoloPosePipeline()
        except Exception as exc:
            print(f"[face-follow] pose pipeline unavailable: {exc}", flush=True)

        self._preview_frames = deque(maxlen=5)
        self._rendered: bytes = b""
        self._rendered_seq = -1
        self._last_seq = -1

        self.detect_ms = 0.0
        self.loop_ms = 0.0
        self.processed = 0
        self.detections_total = 0
        self._latencies = deque(maxlen=40)
        self._errors = 0
        self._last_error = ""
        self.started_at = time.monotonic()

    # ---- lifecycle -------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self.camera.start()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="face-follow")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.5)
            self._thread = None
        self.camera.stop()
        with self._lock:
            self._preview_frames.clear()
            self._rendered = b""
            self._rendered_seq = -1
            self._last_seq = -1
            self.tracker.reset()

    # ---- commands --------------------------------------------------
    def set_mode(self, mode: str) -> dict:
        if mode not in (MODE_AUTO, MODE_MANUAL, MODE_IDLE):
            return {"ok": False, "error": f"unknown mode {mode}"}
        with self._lock:
            self.mode = mode
            if mode == MODE_AUTO:
                # start following from wherever the head currently points
                self.controller.set_angle(self.servo.angle)
                self.controller.config.enabled = True
                self.servo.claim(OWNER_AUTO)
            else:
                self.controller.config.enabled = False
                if mode == MODE_MANUAL:
                    self.servo.claim(OWNER_MANUAL)
                else:
                    self.servo.release(OWNER_AUTO)
                    self.servo.release(OWNER_MANUAL)
        return {"ok": True, "mode": mode}

    def manual(self, payload: dict) -> tuple:
        with self._lock:
            if self.mode == MODE_AUTO:
                return 409, {
                    "ok": False,
                    "error": "自动跟随中，请先切换到手动模式",
                    "status": self.status(),
                }
            if self.mode != MODE_MANUAL:
                self.set_mode(MODE_MANUAL)
            return self.servo.manual_command(payload)

    def recenter(self) -> dict:
        with self._lock:
            self.controller.set_angle(90)
            if hasattr(self.servo, "glide_to"):
                return self.servo.center(source=OWNER_MANUAL, force=True, smooth=True)
            return self.servo.center(source=OWNER_MANUAL, force=True)

    def update_config(self, **kwargs) -> dict:
        with self._lock:
            cfg = self.controller.update_config(**kwargs)
            if "lost_timeout" in kwargs and kwargs["lost_timeout"] is not None:
                self.tracker.lost_timeout = max(0.5, float(kwargs["lost_timeout"]))
            to_save = {k: getattr(cfg, k) for k in PERSISTED_CTRL_KEYS if k in kwargs and kwargs[k] is not None}
            if "lost_timeout" in kwargs and kwargs["lost_timeout"] is not None:
                to_save["lost_timeout"] = self.tracker.lost_timeout
            if to_save:
                save_settings(to_save)
            return {"ok": True, "config": cfg.__dict__}

    def set_invert(self, invert: bool) -> dict:
        return self.update_config(invert=bool(invert))

    def set_rotation(self, degrees) -> dict:
        """Rotate the camera image (0/90/180/270 clockwise) and persist it."""
        return self.set_orientation(rotate=degrees)

    def set_orientation(self, rotate=None, tilt_deg=None, flip_h=None, zoom=None, expand_tilt=None) -> dict:
        """Set camera orientation, framing zoom, and uncropped tilt mode, then persist."""
        with self._lock:
            applied = self.camera.set_orientation(
                rotate=rotate,
                tilt_deg=tilt_deg,
                flip_h=flip_h,
                zoom=zoom,
                expand_tilt=expand_tilt,
            )
            save_settings(applied)
            return {"ok": True, **applied}

    def auto_orient(self, include_tilt: bool = True) -> dict:
        """Probe 0/90/180/270 deg on the live raw frame and straighten tilt via YuNet eyes."""
        raw = self.camera.get_raw_jpeg()
        if not raw:
            return {"ok": False, "error": "摄像头暂无画面，无法自动摆正"}
        arr = np.frombuffer(raw, dtype=np.uint8)
        raw_bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if raw_bgr is None:
            return {"ok": False, "error": "原始画面解码失败"}

        flip_h = self.camera.flip_h
        best_deg = None
        best_face = None
        best_rank = -1.0
        probe_summary = {}

        for deg in ROTATE_CHOICES:
            cand = transform_image(raw_bgr, rotate=deg, tilt_deg=0.0, flip_h=flip_h)
            faces = self.detector.detect_bgr(cand)
            top = max(faces, key=lambda f: f.score * (1.0 + f.area / 40000.0)) if faces else None
            probe_summary[str(deg)] = {
                "faces": len(faces),
                "score": round(top.score, 3) if top else 0.0,
                "roll_deg": round(top.roll_deg, 1) if (top and top.roll_deg is not None) else None,
            }
            if top is not None:
                rank = top.score * (1.0 + min(1.0, top.area / 30000.0) * 0.25)
                if rank > best_rank:
                    best_rank = rank
                    best_deg = deg
                    best_face = top

        if best_deg is None or best_face is None:
            return {
                "ok": False,
                "error": "四个方向均未检测到人脸，请正对摄像头后重试（或手动选择旋转角度）",
                "probe": probe_summary,
            }

        tilt_deg = 0.0
        if include_tilt and best_face.roll_deg is not None:
            # Eye roll_deg > 0 means right side is lower (clockwise tilt); rotate counter-clockwise (-roll_deg).
            # If flip_h is enabled, the eye roll is already measured on the flipped image, so -roll_deg is
            # in post-flip coordinates; transform_image applies tilt BEFORE flip_h, hence invert sign when flip_h.
            corr = best_face.roll_deg if flip_h else -best_face.roll_deg
            if abs(corr) >= 2.0:
                tilt_deg = round(max(-45.0, min(45.0, corr)), 1)

        applied = self.set_orientation(rotate=best_deg, tilt_deg=tilt_deg, flip_h=flip_h)
        self.tracker.reset()
        return {
            "ok": True,
            **applied,
            "detected_score": round(best_face.score, 3),
            "measured_roll_deg": round(best_face.roll_deg, 1) if best_face.roll_deg is not None else None,
            "probe": probe_summary,
        }

    # ---- frame access ----------------------------------------------
    def preview_jpeg(self, seq: int) -> bytes:
        with self._lock:
            return next((jpeg for meta, jpeg in self._preview_frames if meta["seq"] == seq), b"")

    def rendered_jpeg(self) -> bytes:
        with self._lock:
            return self._rendered

    def raw_jpeg(self) -> bytes:
        return self.camera.get_jpeg()

    # ---- main loop -------------------------------------------------
    def _draw(self, img: np.ndarray, out) -> np.ndarray:
        h, w = img.shape[:2]
        cx_mid, cy_mid = w // 2, h // 2
        # frame centre reference
        cv2.line(img, (cx_mid, 0), (cx_mid, h), (90, 90, 90), 1)
        cv2.line(img, (0, cy_mid), (w, cy_mid), (90, 90, 90), 1)
        cv2.circle(img, (cx_mid, cy_mid), 3, (90, 90, 90), -1)

        rot = self.camera.rotate
        tilt = self.camera.tilt_deg
        fliph = self.camera.flip_h
        if rot or abs(tilt) >= 0.1 or fliph:
            tags = []
            if rot:
                tags.append(f"R{rot}")
            if abs(tilt) >= 0.1:
                tags.append(f"T{tilt:+.1f}")
            if fliph:
                tags.append("MIR")
            label = " ".join(tags)
            cv2.putText(
                img,
                label,
                (max(4, w - 8 * len(label) - 6), 14),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.4,
                (170, 220, 210),
                1,
                cv2.LINE_AA,
            )

        for f in out.candidates:
            cv2.rectangle(img, (f.x, f.y), (f.x + f.w, f.y + f.h), (160, 160, 160), 1)

        t = out.track
        if t is not None:
            color = (0, 200, 255) if out.state == "locked" else (0, 120, 255)
            x0 = int(t.cx - t.w / 2)
            y0 = int(t.cy - t.h / 2)
            cv2.rectangle(img, (x0, y0), (x0 + int(t.w), y0 + int(t.h)), color, 2)
            cv2.circle(img, (int(t.cx), int(t.cy)), 4, color, -1)
            cv2.line(img, (cx_mid, cy_mid), (int(t.cx), int(t.cy)), color, 1)
            cv2.putText(
                img,
                f"ID{t.track_id} {'LOST' if t.lost else 'LOCK'}",
                (max(2, x0), max(12, y0 - 4)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.4,
                color,
                1,
                cv2.LINE_AA,
            )
        return img

    def _maybe_pose_turntable(self, obs, now: float) -> None:
        """Drive the turntable from BPU pose when face-follow is not steering.

        Priority order for the shared servo (MG996R):
          1. face-follow AUTO mode actively steering (face locked)
          2. embodied gesture preemption (agent emotes / glance)
          3. pose head-tracking (this path) — only while idle, no live face
             lock, and pose sees a person. Angle steps are rate-limited to
             one move per 1.2s and clamped to the tracker's safe range.
        """
        if not obs or not self.pose_servo_enabled:
            return
        try:
            if self.mode == MODE_AUTO:
                return
            if self.tracker.status().get("state") == "locked":
                return
            if getattr(self.servo, "is_auto_preempted", lambda _t=None: False)(now):
                return
            if not obs.get("person_detected"):
                return
            target = int(obs.get("suggested_turntable_deg") or 90)
            current = int(round(self.servo.angle))
            if abs(target - current) < 5:
                return
            if now - self._pose_last_move_ts < 1.2:
                return
            self._pose_last_move_ts = now
            if hasattr(self.servo, "glide_to"):
                result = self.servo.glide_to(target, source="pose", max_speed_deg_s=42.0, reason="pose_track")
            else:
                result = self.servo.set_angle(target, source="pose")
            if not result.get("ok"):
                self._errors += 1
                self._last_error = f"pose servo: {result.get('error')}"
            else:
                self._pose_moves += 1
        except Exception as exc:
            self._errors += 1
            self._last_error = f"pose turntable: {exc}"

    def _loop(self) -> None:
        while not self._stop.is_set():
            frame = self.camera.get_frame()
            if frame is None or frame.seq == self._last_seq:
                self._stop.wait(0.02)
                continue
            self._last_seq = frame.seq
            t_start = time.monotonic()

            bgr = frame.bgr
            if bgr is None and frame.jpeg:
                try:
                    arr = np.frombuffer(frame.jpeg, dtype=np.uint8)
                    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                except Exception:
                    bgr = None

            try:
                if bgr is not None:
                    faces = self.detector.detect_bgr(bgr, tracking=self.tracker.has_target)
                else:
                    faces = self.detector.detect(frame.jpeg)
            except Exception as exc:
                self._errors += 1
                self._last_error = f"detect: {exc}"
                faces = []
            t_detect = time.monotonic()

            width = (bgr.shape[1] if bgr is not None else frame.width) or 320
            height = (bgr.shape[0] if bgr is not None else frame.height) or 240
            self.tracker.frame_width = width
            self.tracker.frame_height = height

            out = self.tracker.update(faces, now=t_detect)
            with self._lock:
                self.detections_total += len(faces)

            if getattr(self.servo, "is_auto_preempted", lambda _t=None: False)(t_detect):
                # Yield smoothly during an embodied gesture reaction (e.g. swipe-to-flip glance)
                self.controller.set_angle(self.servo.angle)
            else:
                new_angle = self.controller.step(out, width, now=t_detect)
                if new_angle is not None:
                    if hasattr(self.servo, "glide_to"):
                        result = self.servo.glide_to(
                            new_angle,
                            source=OWNER_AUTO,
                            max_speed_deg_s=48.0,
                            reason="face_follow",
                        )
                    else:
                        result = self.servo.set_angle(new_angle, source=OWNER_AUTO)
                    if not result["ok"]:
                        self._errors += 1
                        self._last_error = f"servo: {result.get('error')}"

            points = []
            # BPU pose pipeline: every Nth frame, full YOLO11-Pose on the raw BGR.
            # Non-fatal by design — a pose failure never affects face-follow.
            if self.pose_pipeline is not None and self.pose_pipeline.available:
                self._pose_seq += 1
                if self._pose_seq >= self.pose_every_n:
                    self._pose_seq = 0
                    try:
                        obs = self.pose_pipeline.infer_bgr(bgr)
                        if obs and obs.get("person_detected"):
                            points = getattr(self.pose_pipeline, "last_points", [])
                        self._maybe_pose_turntable(obs, t_detect)
                    except Exception as exc:
                        self._errors += 1
                        self._last_error = f"pose: {exc}"

            # Keep references to existing transformed JPEGs, never encode extra frames.
            if frame.jpeg:
                meta = {"seq": frame.seq, "width": width, "height": height,
                        "faces": [face.as_dict() for face in faces], "poses": [points] if points else []}
                with self._lock:
                    self._preview_frames.append((meta, frame.jpeg))

            # annotate for the dashboard
            try:
                if bgr is not None:
                    img = self._draw(bgr.copy(), out)
                    ok, enc = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
                    if ok:
                        with self._lock:
                            self._rendered = enc.tobytes()
                            self._rendered_seq = frame.seq
            except Exception as exc:
                self._errors += 1
                self._last_error = f"render: {exc}"

            t_end = time.monotonic()
            self.detect_ms = (t_detect - t_start) * 1000
            self.loop_ms = (t_end - t_start) * 1000
            self._latencies.append((t_end - frame.captured_at) * 1000)
            self.processed += 1

    # ---- status ----------------------------------------------------
    def status(self) -> dict:
        cam = self.camera.status()
        with self._lock:
            lat = list(self._latencies)
            avg_lat = sum(lat) / len(lat) if lat else 0.0
            return {
                "mode": self.mode,
                "uptime_s": round(time.monotonic() - self.started_at, 1),
                "camera": cam,
                "detector": self.detector.info(),
                "tracker": self.tracker.status(),
                "controller": self.controller.status(),
                "servo": self.servo.status(),
                # Keep a pose hit visible for two camera frames without mixing frame IDs.
                "overlay": next((meta for meta, _ in list(self._preview_frames)[-2:] if meta["poses"]),
                                self._preview_frames[-1][0] if self._preview_frames else None),
                "processed_frames": self.processed,
                "detections_total": self.detections_total,
                "detect_ms": round(self.detect_ms, 1),
                "loop_ms": round(self.loop_ms, 1),
                "display_latency_ms": round(avg_lat, 1),
                "errors": self._errors,
                "last_error": self._last_error,
                "target_lost": self.tracker.status().get("state") != "locked",
                "calibration": self.calibrator.status(),
                "pose": (
                    self.pose_pipeline.status()
                    if self.pose_pipeline is not None
                    else {"available": False}
                ),
                "pose_turntable_moves": self._pose_moves,
            }

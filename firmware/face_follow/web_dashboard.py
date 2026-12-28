"""WebDashboard: HTTP endpoints for the face-follow console.

Mounted into the existing AURA-X5 hdmi_server handler so the feature lives in
the same web system (same port, same origin checks) instead of a separate app.

    GET  /api/follow/status          JSON telemetry
    GET  /follow/stream              MJPEG (annotated frames)
    GET  /follow/snapshot.jpg        single annotated frame
    POST /api/follow/command         mode / manual motion / tuning
"""

from __future__ import annotations

import ipaddress
import json
import time
from typing import Optional

from .face_follow_service import MODE_AUTO, MODE_IDLE, MODE_MANUAL, FaceFollowService


class FaceFollowHTTP:
    """Mix into the AURA-X5 HTTP handler; sets `follow_service` at class level."""

    follow_service: Optional[FaceFollowService] = None
    camera_owner = None

    # ---- helpers ---------------------------------------------------
    def _follow_json(self, obj: dict, status: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _follow_same_origin(self) -> bool:
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin", "")
        fetch_site = self.headers.get("Sec-Fetch-Site", "")
        try:
            client_ip = ipaddress.ip_address(self.client_address[0])
        except ValueError:
            return False
        # Browsers omit Sec-Fetch-Site on plain HTTP LAN origins (non-HTTPS, non-localhost),
        # so accept empty Sec-Fetch-Site when Origin strictly matches http://<Host>.
        return bool(
            (client_ip.is_private or client_ip.is_loopback)
            and host
            and origin == "http://" + host
            and fetch_site in ("", "same-origin", "none")
        )

    # ---- GET -------------------------------------------------------
    def follow_get(self) -> bool:
        """Return True when the request was handled here."""
        svc = self.follow_service
        if svc is None:
            return False

        if self.path.startswith("/api/follow/status"):
            self._follow_json({"ok": True, "state": svc.status()})
            return True

        if self.path.startswith("/follow/snapshot.jpg"):
            if self.camera_owner is not None and self.camera_owner.is_blocked():
                self.send_error(403, "camera blocked by privacy shield or kill switch")
                return True
            from urllib.parse import parse_qs, urlsplit
            query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
            if "frame" in query:
                seq = query["frame"][0]
                jpg = svc.preview_jpeg(int(seq)) if seq.isdecimal() and len(seq) <= 18 else b""
            else:
                jpg = svc.rendered_jpeg() or svc.raw_jpeg()
            if not jpg:
                self.send_error(503, "camera standby or no frame yet")
                return True
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(jpg)))
            self.end_headers()
            self.wfile.write(jpg)
            return True

        if self.path.startswith("/follow/stream"):
            if self.camera_owner is not None and self.camera_owner.is_blocked():
                self.send_error(403, "camera blocked by privacy shield or kill switch")
                return True
            self.send_response(200)
            self.send_header("Age", "0")
            self.send_header("Cache-Control", "no-cache, private")
            self.send_header("Pragma", "no-cache")
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()
            last = b""
            try:
                while True:
                    if self.camera_owner is not None and self.camera_owner.is_blocked():
                        break
                    jpg = svc.rendered_jpeg()
                    if jpg and jpg != last:
                        last = jpg
                        self.wfile.write(b"--frame\r\n")
                        self.wfile.write(b"Content-Type: image/jpeg\r\n")
                        self.wfile.write(f"Content-Length: {len(jpg)}\r\n\r\n".encode())
                        self.wfile.write(jpg)
                        self.wfile.write(b"\r\n")
                        self.wfile.flush()
                    time.sleep(0.03)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            return True

        return False

    # ---- POST ------------------------------------------------------
    def follow_post(self) -> bool:
        svc = self.follow_service
        if svc is None or not self.path.startswith("/api/follow/command"):
            return False

        if not self._follow_same_origin():
            self._follow_json(
                {"ok": False, "error": "Open this page from the RDK on the same local network"},
                403,
            )
            return True

        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 1 <= size <= 1024 or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                raise ValueError("Invalid request")
            self.connection.settimeout(3)
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise ValueError("Incomplete request")
            payload = json.loads(raw)
        except (ValueError, OSError):
            self._follow_json({"ok": False, "error": "Invalid request"}, 400)
            return True

        action = payload.get("action", "")
        code, reply = 400, {"ok": False, "error": f"unsupported action: {action}"}

        if action in ("mode_auto", "mode_manual", "mode_idle"):
            mode = {
                "mode_auto": MODE_AUTO,
                "mode_manual": MODE_MANUAL,
                "mode_idle": MODE_IDLE,
            }[action]
            reply = svc.set_mode(mode)
            code = 200 if reply.get("ok") else 400
        elif action in ("left", "right", "center", "stop", "angle"):
            code, reply = svc.manual(payload)
        elif action == "recenter":
            reply = svc.recenter()
            code = 200 if reply.get("ok") else 503
        elif action == "tune":
            kwargs = {}
            for key in ("sensitivity", "deadzone", "max_step_deg", "gain_deg", "recenter_after_s"):
                if key in payload:
                    try:
                        kwargs[key] = float(payload[key])
                    except (TypeError, ValueError):
                        pass
            if "invert" in payload:
                kwargs["invert"] = bool(payload["invert"])
            if "lost_timeout" in payload:
                try:
                    kwargs["lost_timeout"] = float(payload["lost_timeout"])
                except (TypeError, ValueError):
                    pass
            if "score_threshold" in payload:
                try:
                    svc.detector.score_threshold = max(0.3, min(0.9, float(payload["score_threshold"])))
                except (TypeError, ValueError):
                    pass
            reply = svc.update_config(**kwargs)
            reply["detector"] = svc.detector.info()
            code = 200
        elif action == "reset_tracker":
            svc.tracker.reset()
            reply = {"ok": True}
            code = 200
        elif action == "set_rotation":
            if "rotate" not in payload:
                self._follow_json({"ok": False, "error": "rotate is required"}, 400)
                return True
            reply = svc.set_rotation(payload.get("rotate"))
            code = 200 if reply.get("ok") else 400
            if reply.get("ok"):
                svc.tracker.reset()
        elif action == "set_orientation":
            kwargs = {}
            if "rotate" in payload:
                kwargs["rotate"] = payload.get("rotate")
            if "tilt_deg" in payload:
                kwargs["tilt_deg"] = payload.get("tilt_deg")
            if "flip_h" in payload:
                kwargs["flip_h"] = bool(payload.get("flip_h"))
            if "zoom" in payload:
                kwargs["zoom"] = payload.get("zoom")
            if "expand_tilt" in payload:
                kwargs["expand_tilt"] = bool(payload.get("expand_tilt"))
            if not kwargs:
                self._follow_json({"ok": False, "error": "rotate, tilt_deg, flip_h, zoom or expand_tilt is required"}, 400)
                return True
            reply = svc.set_orientation(**kwargs)
            code = 200 if reply.get("ok") else 400
            if reply.get("ok"):
                svc.tracker.reset()
        elif action == "auto_orient":
            include_tilt = bool(payload.get("include_tilt", True))
            reply = svc.auto_orient(include_tilt=include_tilt)
            code = 200 if reply.get("ok") else 409
        elif action == "calibrate_direction":
            reply = svc.calibrator.start()
            code = 200 if reply.get("ok") else 409

        reply["state"] = svc.status()
        self._follow_json(reply, code)
        return True

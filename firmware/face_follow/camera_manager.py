"""CameraManager: YB-MEV04 wired UART (CH341) JPEG acquisition.

Single owner of /dev/ttyUSB0. Frames arrive as WHCM-framed JPEG over 460800 8N1,
pushed continuously by the camera firmware (no handshake required).

Frame layout (little endian):
    b"WHCM" (4) | length uint32 | checksum uint16 | JPEG payload
    checksum = Fletcher-251 over the payload (s1 seed 0x1234, modulus 251)
"""

from __future__ import annotations

import glob
import math
import os
import struct
import threading
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple

MAGIC = b"WHCM"
HEADER_LEN = 10
MIN_LEN = 500
MAX_LEN = 60000


def whcm_checksum(data: bytes) -> int:
    s1 = 0x1234
    s2 = 0
    for b in data:
        s1 = (s1 + b) % 251
        s2 = (s2 + s1) % 251
    return ((s2 & 0xFF) << 8) | (s1 & 0xFF)


def extract_whcm_frames(buf: bytearray) -> List[bytes]:
    """Return every complete, checksum-verified JPEG frame in the stream buffer."""
    frames: List[bytes] = []
    while True:
        idx = buf.find(MAGIC)
        if idx < 0:
            if len(buf) > 3:
                del buf[:-3]
            break
        if idx > 0:
            del buf[:idx]
        if len(buf) < HEADER_LEN:
            break
        length, ck_exp = struct.unpack_from("<IH", buf, 4)
        if length < MIN_LEN or length > MAX_LEN:
            del buf[:4]
            continue
        total = HEADER_LEN + length
        if len(buf) < total:
            break
        payload = bytes(buf[HEADER_LEN:total])
        del buf[:total]
        if payload[:2] == b"\xff\xd8" and whcm_checksum(payload) == ck_exp:
            frames.append(payload)
    return frames


@dataclass
class Frame:
    jpeg: bytes
    seq: int
    captured_at: float  # time.monotonic() when the frame completed
    width: int = 0
    height: int = 0
    bgr: Optional[object] = None
    raw_jpeg: bytes = b""


# Clockwise rotation applied to every decoded frame so the image matches the
# physical mounting of the camera (the sensor may be mounted sideways or tilted).
ROTATE_CHOICES = (0, 90, 180, 270)
TILT_MIN_DEG = -45.0
TILT_MAX_DEG = 45.0
ZOOM_MIN = 1.0
ZOOM_MAX = 2.0


def rotate_image(img, degrees: int):
    """Rotate a decoded BGR image clockwise by 0/90/180/270 degrees."""
    if not degrees:
        return img
    import cv2  # type: ignore

    code = {
        90: cv2.ROTATE_90_CLOCKWISE,
        180: cv2.ROTATE_180,
        270: cv2.ROTATE_90_COUNTERCLOCKWISE,
    }[degrees]
    return cv2.rotate(img, code)


def transform_image(
    img,
    rotate: int = 0,
    tilt_deg: float = 0.0,
    flip_h: bool = False,
    zoom: float = 1.0,
    expand_tilt: bool = False,
):
    """Apply coarse rotation, tilt correction (optionally uncropped), horizontal flip, and framing zoom."""
    out = rotate_image(img, rotate) if rotate else img
    if abs(tilt_deg) >= 0.1:
        import cv2  # type: ignore

        h, w = out.shape[:2]
        # OpenCV uses counter-clockwise positive angles; negate so positive tilt_deg is clockwise.
        mat = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), -float(tilt_deg), 1.0)
        if expand_tilt:
            cos_a = abs(mat[0, 0])
            sin_a = abs(mat[0, 1])
            new_w = int(math.ceil(h * sin_a + w * cos_a))
            new_h = int(math.ceil(h * cos_a + w * sin_a))
            mat[0, 2] += (new_w - w) / 2.0
            mat[1, 2] += (new_h - h) / 2.0
            dst_size = (new_w, new_h)
        else:
            dst_size = (w, h)
        out = cv2.warpAffine(
            out,
            mat,
            dst_size,
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(16, 20, 27),
        )
    if flip_h:
        import cv2  # type: ignore

        out = cv2.flip(out, 1)
    z = max(ZOOM_MIN, min(ZOOM_MAX, float(zoom or 1.0)))
    if z > 1.01:
        import cv2  # type: ignore

        h, w = out.shape[:2]
        cw = max(32, int(round(w / z)))
        ch = max(32, int(round(h / z)))
        x0 = max(0, (w - cw) // 2)
        y0 = max(0, (h - ch) // 2)
        crop = out[y0 : y0 + ch, x0 : x0 + cw]
        out = cv2.resize(crop, (w, h), interpolation=cv2.INTER_LINEAR)
    return out


class CameraManager:
    """Background reader keeping the newest verified frame; thread-safe."""

    def __init__(
        self,
        port: Optional[str] = None,
        baud: int = 460800,
        rotate: int = 0,
        tilt_deg: float = 0.0,
        flip_h: bool = False,
        zoom: float = 1.0,
        expand_tilt: bool = True,
        source: Optional[str] = None,
        uvc_device: Optional[str] = None,
        uvc_size: Optional[Tuple[int, int]] = None,
    ) -> None:
        self.port = port
        self.baud = baud
        self._source = (source or os.environ.get("AURA_CAMERA_SOURCE") or "uart").strip().lower()
        self._uvc_device = uvc_device or os.environ.get("AURA_CAMERA_DEVICE") or "/dev/video0"
        self._uvc_size = uvc_size or self._parse_uvc_size(os.environ.get("AURA_CAMERA_RES", "640x480"))
        self._rotate = self._normalise_rotate(rotate)
        self._tilt_deg = self._normalise_tilt(tilt_deg)
        self._flip_h = bool(flip_h)
        self._zoom = self._normalise_zoom(zoom)
        self._expand_tilt = bool(expand_tilt)
        self._lock = threading.Lock()
        self._frame: Optional[Frame] = None
        self._seq = 0
        self._rx_bytes = 0
        self._bad_frames = 0
        self._errors = 0
        self._device = ""
        self._connected = False
        self._fps = 0.0
        self._fps_window: List[float] = []
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @staticmethod
    def _parse_uvc_size(spec: str) -> Tuple[int, int]:
        try:
            parts = str(spec).lower().split("x")
            if len(parts) == 2:
                return max(160, min(1920, int(parts[0]))), max(120, min(1080, int(parts[1])))
        except (TypeError, ValueError):
            pass
        return (640, 480)

    # ---- orientation ----------------------------------------------
    @staticmethod
    def _normalise_rotate(value) -> int:
        try:
            deg = int(value) % 360
        except (TypeError, ValueError):
            return 0
        return deg if deg in ROTATE_CHOICES else 0

    @staticmethod
    def _normalise_tilt(value) -> float:
        try:
            deg = float(value)
        except (TypeError, ValueError):
            return 0.0
        deg = max(TILT_MIN_DEG, min(TILT_MAX_DEG, deg))
        return round(deg, 1)

    @staticmethod
    def _normalise_zoom(value) -> float:
        try:
            z = float(value)
        except (TypeError, ValueError):
            return 1.0
        return round(max(ZOOM_MIN, min(ZOOM_MAX, z)), 2)

    @property
    def rotate(self) -> int:
        with self._lock:
            return self._rotate

    @property
    def tilt_deg(self) -> float:
        with self._lock:
            return self._tilt_deg

    @property
    def flip_h(self) -> bool:
        with self._lock:
            return self._flip_h

    @property
    def zoom(self) -> float:
        with self._lock:
            return self._zoom

    @property
    def expand_tilt(self) -> bool:
        with self._lock:
            return self._expand_tilt

    def set_rotate(self, value) -> int:
        """Set the clockwise rotation (0/90/180/270) applied to new frames."""
        deg = self._normalise_rotate(value)
        with self._lock:
            self._rotate = deg
        return deg

    def set_tilt(self, value) -> float:
        """Set fine clockwise tilt correction (-45..+45 deg) applied to new frames."""
        deg = self._normalise_tilt(value)
        with self._lock:
            self._tilt_deg = deg
        return deg

    def set_flip_h(self, value) -> bool:
        """Enable or disable horizontal mirror flip."""
        flag = bool(value)
        with self._lock:
            self._flip_h = flag
        return flag

    def set_zoom(self, value) -> float:
        """Set framing zoom (1.0 = full wide sensor FOV, up to 2.0x)."""
        z = self._normalise_zoom(value)
        with self._lock:
            self._zoom = z
        return z

    def set_orientation(
        self,
        rotate=None,
        tilt_deg=None,
        flip_h=None,
        zoom=None,
        expand_tilt=None,
    ) -> dict:
        with self._lock:
            if rotate is not None:
                self._rotate = self._normalise_rotate(rotate)
            if tilt_deg is not None:
                self._tilt_deg = self._normalise_tilt(tilt_deg)
            if flip_h is not None:
                self._flip_h = bool(flip_h)
            if zoom is not None:
                self._zoom = self._normalise_zoom(zoom)
            if expand_tilt is not None:
                self._expand_tilt = bool(expand_tilt)
            return {
                "rotate": self._rotate,
                "tilt_deg": self._tilt_deg,
                "flip_h": self._flip_h,
                "zoom": self._zoom,
                "expand_tilt": self._expand_tilt,
            }

    # ---- lifecycle -------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="yb-cam")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        with self._lock:
            self._connected = False
            self._frame = None
            self._fps = 0.0
            self._fps_window.clear()

    # ---- data access ----------------------------------------------
    def get_frame(self) -> Optional[Frame]:
        with self._lock:
            return self._frame

    def get_jpeg(self) -> bytes:
        with self._lock:
            return self._frame.jpeg if self._frame else b""

    def get_raw_jpeg(self) -> bytes:
        with self._lock:
            if not self._frame:
                return b""
            return self._frame.raw_jpeg or self._frame.jpeg

    def status(self) -> dict:
        with self._lock:
            f = self._frame
            age = (time.monotonic() - f.captured_at) if f else None
            return {
                "source": self._source,
                "device": self._device,
                "baud": self.baud,
                "rotate": self._rotate,
                "tilt_deg": self._tilt_deg,
                "flip_h": self._flip_h,
                "zoom": self._zoom,
                "expand_tilt": self._expand_tilt,
                "connected": self._connected,
                "streaming": bool(f) and age is not None and age < 2.0,
                "frames_ok": self._seq,
                "frames_bad": self._bad_frames,
                "serial_errors": self._errors,
                "rx_bytes": self._rx_bytes,
                "fps": round(self._fps, 2),
                "width": f.width if f else 0,
                "height": f.height if f else 0,
                "frame_bytes": len(f.jpeg) if f else 0,
                "frame_age_ms": round(age * 1000) if age is not None else None,
            }

    # ---- internals -------------------------------------------------
    def _candidates(self) -> List[str]:
        if self.port:
            return [self.port]
        return sorted(glob.glob("/dev/ttyUSB*")) + sorted(glob.glob("/dev/ttyACM*"))

    def _loop_uvc(self) -> None:
        try:
            import cv2  # type: ignore
        except Exception as exc:
            print(f"[CameraManager] opencv unavailable for UVC: {exc}", flush=True)
            return

        w_req, h_req = self._uvc_size
        while not self._stop.is_set():
            dev = self._uvc_device
            cap = cv2.VideoCapture(dev, cv2.CAP_V4L2) if hasattr(cv2, "CAP_V4L2") else cv2.VideoCapture(dev)
            if not cap.isOpened():
                with self._lock:
                    self._errors += 1
                    self._connected = False
                cap.release()
                self._stop.wait(1.0)
                continue
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, float(w_req))
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, float(h_req))
            with self._lock:
                self._device = str(dev)
                self._connected = True
            print(f"[CameraManager] reading UVC {dev} @ {w_req}x{h_req}", flush=True)
            try:
                while not self._stop.is_set():
                    ok_read, img = cap.read()
                    if not ok_read or img is None:
                        time.sleep(0.02)
                        continue
                    now = time.monotonic()
                    ok_raw, raw_enc = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
                    raw_bytes = raw_enc.tobytes() if ok_raw else b""
                    with self._lock:
                        rotate = self._rotate
                        tilt_deg = self._tilt_deg
                        flip_h = self._flip_h
                        zoom = self._zoom
                        expand_tilt = self._expand_tilt
                    if rotate or abs(tilt_deg) >= 0.1 or flip_h or zoom > 1.01:
                        img = transform_image(
                            img,
                            rotate=rotate,
                            tilt_deg=tilt_deg,
                            flip_h=flip_h,
                            zoom=zoom,
                            expand_tilt=expand_tilt,
                        )
                        ok_enc, enc = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
                        latest = enc.tobytes() if ok_enc else raw_bytes
                    else:
                        latest = raw_bytes
                    h, w = img.shape[:2]
                    with self._lock:
                        self._seq += 1
                        self._rx_bytes += len(latest)
                        self._frame = Frame(
                            latest,
                            self._seq,
                            now,
                            w,
                            h,
                            bgr=img,
                            raw_jpeg=raw_bytes,
                        )
                        self._fps_window.append(now)
                        cutoff = now - 3.0
                        self._fps_window = [t for t in self._fps_window if t >= cutoff]
                        self._fps = len(self._fps_window) / 3.0 if len(self._fps_window) > 1 else 0.0
            except Exception as exc:
                with self._lock:
                    self._errors += 1
                    self._connected = False
                print(f"[CameraManager] UVC error on {dev}: {exc}", flush=True)
            finally:
                cap.release()
                with self._lock:
                    self._connected = False
            self._stop.wait(0.5)

    def _loop(self) -> None:
        if self._source == "uvc":
            self._loop_uvc()
            return
        try:
            import serial  # type: ignore
        except Exception as exc:
            print(f"[CameraManager] pyserial unavailable: {exc}", flush=True)
            return

        while not self._stop.is_set():
            ports = self._candidates()
            if not ports:
                self._stop.wait(1.0)
                continue
            for dev in ports:
                if self._stop.is_set():
                    break
                try:
                    ser = serial.Serial(dev, self.baud, timeout=0.2)
                    # pyserial asserts DTR and RTS on open. On the YB-MEV04 board
                    # those lines drive EN/IO0, so leaving them asserted holds the
                    # ESP32 in reset / download mode and the stream goes silent
                    # after a few frames. Both must idle de-asserted.
                    ser.dtr = False
                    ser.rts = False
                except Exception as exc:
                    with self._lock:
                        self._errors += 1
                    print(f"[CameraManager] open {dev} failed: {exc}", flush=True)
                    continue
                buf = bytearray()
                with self._lock:
                    self._device = dev
                    self._connected = True
                print(f"[CameraManager] reading {dev} @ {self.baud}", flush=True)
                # Watchdog: if no bytes arrive for this long after a successful
                # open, the YB-MEV04 ESP32 firmware has hung (stream goes fully
                # silent — no partial data, no errors). Pulse EN via DTR/RTS to
                # hard-reset the module, then reopen.
                SILENCE_LIMIT_S = 8.0
                last_rx = time.monotonic()
                ever_rx = False
                try:
                    while not self._stop.is_set():
                        chunk = ser.read(16384)
                        if not chunk:
                            if ever_rx and (time.monotonic() - last_rx) > SILENCE_LIMIT_S:
                                print(
                                    f"[CameraManager] stream silent >{SILENCE_LIMIT_S}s, "
                                    "pulsing EN to reset module",
                                    flush=True,
                                )
                                try:
                                    # Assert then de-assert: EN is driven by DTR/RTS
                                    # on this board; the pulse hard-resets the ESP32.
                                    ser.dtr = True
                                    ser.rts = True
                                    time.sleep(0.2)
                                    ser.dtr = False
                                    ser.rts = False
                                    last_rx = time.monotonic()
                                except Exception:
                                    pass
                                continue
                            continue
                        now = time.monotonic()
                        if not ever_rx:
                            ever_rx = True
                        last_rx = now
                        with self._lock:
                            self._rx_bytes += len(chunk)
                        buf.extend(chunk)
                        if len(buf) > 262144:
                            del buf[:-131072]
                        frames = extract_whcm_frames(buf)
                        if not frames:
                            continue
                        raw_latest = frames[-1]
                        latest = raw_latest
                        w = h = 0
                        bgr = None
                        try:
                            import cv2  # type: ignore
                            import numpy as np  # type: ignore

                            arr = np.frombuffer(raw_latest, dtype=np.uint8)
                            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                            if img is not None:
                                with self._lock:
                                    rotate = self._rotate
                                    tilt_deg = self._tilt_deg
                                    flip_h = self._flip_h
                                    zoom = self._zoom
                                    expand_tilt = self._expand_tilt
                                transformed = bool(rotate or abs(tilt_deg) >= 0.1 or flip_h or zoom > 1.01)
                                if transformed:
                                    img = transform_image(
                                        img,
                                        rotate=rotate,
                                        tilt_deg=tilt_deg,
                                        flip_h=flip_h,
                                        zoom=zoom,
                                        expand_tilt=expand_tilt,
                                    )
                                    ok, enc = cv2.imencode(
                                        ".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 88]
                                    )
                                    if ok:
                                        latest = enc.tobytes()
                                bgr = img
                                h, w = img.shape[:2]
                        except Exception:
                            pass
                        with self._lock:
                            self._seq += len(frames)
                            self._frame = Frame(
                                latest,
                                self._seq,
                                now,
                                w,
                                h,
                                bgr=bgr,
                                raw_jpeg=raw_latest,
                            )
                            self._fps_window.append(now)
                            cutoff = now - 3.0
                            self._fps_window = [t for t in self._fps_window if t >= cutoff]
                            self._fps = len(self._fps_window) / 3.0 if len(self._fps_window) > 1 else 0.0
                except Exception as exc:
                    with self._lock:
                        self._errors += 1
                        self._connected = False
                    print(f"[CameraManager] serial error on {dev}: {exc}", flush=True)
                finally:
                    try:
                        ser.close()
                    except Exception:
                        pass
                    with self._lock:
                        self._connected = False
            self._stop.wait(0.3)

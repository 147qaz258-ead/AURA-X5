"""YB-MEV04 (Yahboom, ESP32-S3 + GC2145) wired UART camera receiver + MJPEG web viewer.

Runs on D-Robotics RDK X5. Reads JPEG frames streamed over the on-board CH341 USB-UART
(/dev/ttyUSB0 @ 460800 8N1) using the WHCM framing protocol, verifies each frame with the
Fletcher-251 checksum, and serves the latest frame as an MJPEG stream over HTTP.

Frame layout (little endian):
    magic   : b"WHCM"                      (4 bytes)
    length  : uint32                        (JPEG payload size, 500..60000)
    cksum   : uint16                        (Fletcher-251 over the payload)
    payload : JPEG bytes (starts ffd8, ends ffd9)

Usage:
    python3 yb_cam_stream.py --dump /tmp/frame.jpg     # grab frames and save one
    python3 yb_cam_stream.py --port 8088               # serve web viewer
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAGIC = b"WHCM"
HEADER_LEN = 10
MIN_LEN = 500
MAX_LEN = 60000


def whcm_checksum(data: bytes) -> int:
    """Fletcher-251 checksum used by the YB-MEV04 wired UART JPEG firmware."""
    s1 = 0x1234
    s2 = 0
    for b in data:
        s1 = (s1 + b) % 251
        s2 = (s2 + s1) % 251
    return ((s2 & 0xFF) << 8) | (s1 & 0xFF)


def extract_whcm_frames(buf: bytearray) -> list[bytes]:
    """Pull every complete, checksum-verified JPEG frame out of a streaming buffer."""
    frames: list[bytes] = []
    while True:
        idx = buf.find(MAGIC)
        if idx < 0:
            if len(buf) > 3:
                del buf[:-3]  # magic may straddle a read boundary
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


class CameraSource:
    """Background reader that keeps the most recent verified JPEG frame in memory."""

    def __init__(self, port: str | None, baud: int) -> None:
        self.port = port
        self.baud = baud
        self._lock = threading.Lock()
        self._jpg: bytes = b""
        self._ts: float = 0.0
        self._seq: int = 0
        self._bytes: int = 0
        self._dropped: int = 0
        self._errors: int = 0
        self._dev: str = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- public API -------------------------------------------------
    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, daemon=True, name="yb-cam-rx")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def frame(self) -> bytes:
        with self._lock:
            return self._jpg

    def status(self) -> dict:
        with self._lock:
            age = time.monotonic() - self._ts if self._ts else None
            return {
                "device": self._dev,
                "baud": self.baud,
                "frames_ok": self._seq,
                "frames_bad": self._dropped,
                "serial_errors": self._errors,
                "rx_bytes": self._bytes,
                "last_frame_bytes": len(self._jpg),
                "age_s": round(age, 2) if age is not None else None,
                "streaming": bool(self._jpg) and age is not None and age < 3.0,
            }

    # --- internals --------------------------------------------------
    def _candidate_ports(self) -> list[str]:
        if self.port:
            return [self.port]
        return sorted(glob.glob("/dev/ttyUSB*")) + sorted(glob.glob("/dev/ttyACM*"))

    def _loop(self) -> None:
        try:
            import serial  # type: ignore
        except Exception as exc:  # pragma: no cover
            print(f"[CAM] pyserial unavailable: {exc}", flush=True)
            return

        while not self._stop.is_set():
            ports = self._candidate_ports()
            if not ports:
                self._stop.wait(1.0)
                continue
            for dev in ports:
                if self._stop.is_set():
                    break
                try:
                    ser = serial.Serial(dev, self.baud, timeout=0.2)
                except Exception as exc:
                    with self._lock:
                        self._errors += 1
                    print(f"[CAM] open {dev} failed: {exc}", flush=True)
                    continue
                buf = bytearray()
                print(f"[CAM] listening on {dev} @ {self.baud}", flush=True)
                try:
                    while not self._stop.is_set():
                        chunk = ser.read(16384)
                        if not chunk:
                            continue
                        with self._lock:
                            self._bytes += len(chunk)
                        buf.extend(chunk)
                        if len(buf) > 262144:
                            del buf[:-131072]
                        frames = extract_whcm_frames(buf)
                        if frames:
                            latest = frames[-1]
                            with self._lock:
                                self._jpg = latest
                                self._ts = time.monotonic()
                                self._seq += len(frames)
                                self._dev = dev
                        # frames that failed checksum are silently discarded by the parser
                except Exception as exc:
                    with self._lock:
                        self._errors += 1
                    print(f"[CAM] serial error on {dev}: {exc}", flush=True)
                finally:
                    try:
                        ser.close()
                    except Exception:
                        pass
            self._stop.wait(0.3)


PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>YB-MEV04 实时画面 (RDK X5)</title>
<style>
  body{margin:0;background:#111;color:#eee;font-family:system-ui,sans-serif}
  header{padding:10px 16px;background:#1b1b1b;border-bottom:1px solid #2c2c2c;font-size:14px}
  #wrap{display:flex;justify-content:center;padding:12px}
  img{max-width:100%;border:1px solid #333;border-radius:6px;image-rendering:auto}
  #s{color:#8f8;font-family:ui-monospace,monospace}
  .bad{color:#f66}
</style></head><body>
<header>YB-MEV04 (Yahboom GC2145) · CH341 有线 UART @ __BAUD__ · <span id="s">loading…</span></header>
<div id="wrap"><img id="v" src="/stream" alt="stream"></div>
<script>
async function poll(){
  try{
    const r=await fetch('/status'); const d=await r.json();
    const el=document.getElementById('s');
    el.textContent = d.streaming
      ? `OK ${d.device} · ${d.frames_ok} 帧 · ${d.last_frame_bytes}B/帧 · ${d.age_s}s`
      : `等待数据… (${d.device||'no device'})`;
    el.className = d.streaming ? '' : 'bad';
  }catch(e){}
}
setInterval(poll,1000); poll();
</script></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    cam: CameraSource

    def log_message(self, fmt: str, *args) -> None:  # silence access log
        pass

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/status"):
            body = json.dumps(self.cam.status()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/snapshot.jpg"):
            jpg = self.cam.frame()
            if not jpg:
                self.send_error(503, "no frame yet")
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(jpg)))
            self.end_headers()
            self.wfile.write(jpg)
            return
        if self.path.startswith("/stream"):
            self.send_response(200)
            self.send_header("Age", "0")
            self.send_header("Cache-Control", "no-cache, private")
            self.send_header("Pragma", "no-cache")
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()
            last = b""
            try:
                while True:
                    jpg = self.cam.frame()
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
                return
            return
        page = PAGE.replace("__BAUD__", str(self.cam.baud)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=None, help="serial device (default: scan /dev/ttyUSB*)")
    ap.add_argument("--baud", type=int, default=460800)
    ap.add_argument("--http-port", type=int, default=8088)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--dump", default=None, help="save one frame to this path then exit")
    ap.add_argument("--wait", type=float, default=8.0, help="max seconds to wait for a frame")
    args = ap.parse_args()

    cam = CameraSource(args.port, args.baud)
    cam.start()

    if args.dump:
        t0 = time.time()
        while time.time() - t0 < args.wait:
            if cam.frame():
                with open(args.dump, "wb") as f:
                    f.write(cam.frame())
                print(f"[CAM] saved {len(cam.frame())} bytes -> {args.dump}")
                print(json.dumps(cam.status(), ensure_ascii=False))
                cam.stop()
                return
            time.sleep(0.1)
        print("[CAM] no frame received")
        print(json.dumps(cam.status(), ensure_ascii=False))
        cam.stop()
        sys.exit(2)

    Handler.cam = cam
    srv = ThreadingHTTPServer((args.host, args.http_port), Handler)
    print(f"[HTTP] http://{args.host}:{args.http_port}/  (/stream /snapshot.jpg /status)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        cam.stop()


if __name__ == "__main__":
    main()

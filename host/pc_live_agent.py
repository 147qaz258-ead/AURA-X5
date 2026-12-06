"""AURA-X5 PC Host Live Agent: Auto-discovers RDK X5 on LAN (or uses AURA_RDK_WS/--host),
streams Windows screen preview + proactive proposals to RDK X5 BPU, enforces privacy blocklist
& 60s dedup cooldown, executes approved whitelisted actions, and verifies post-action changes.
"""
import argparse
import asyncio
import base64
import concurrent.futures
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import time
from typing import Optional
import numpy as np
from PIL import ImageGrab
import websockets

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from host.pc_daemon import FrameEvent, ScreenChangeDetector
from host.proactive_engine import ProactiveAgentEngine, execute_whitelisted_pc_action

RDK_MAC_ADDR = "cc-c8-37-68-42-66"


def _tcp_open(ip: str, port: int = 8765, timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def discover_rdk_ws_url(explicit_host: Optional[str] = None, port: int = 8765) -> str:
    """Resolve RDK X5 WebSocket URL via explicit flag, env var, or Windows SendARP + port probe."""
    if explicit_host:
        if explicit_host.startswith("ws://") or explicit_host.startswith("wss://"):
            return explicit_host
        return f"ws://{explicit_host}:{port}"

    env_url = os.environ.get("AURA_RDK_WS", "").strip()
    if env_url:
        return env_url

    if os.name == "nt":
        try:
            iphlpapi = ctypes.WinDLL("iphlpapi")
            SendARP = iphlpapi.SendARP
            SendARP.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
            SendARP.restype = ctypes.c_uint32

            def arp_one(ip_str: str):
                dest = struct.unpack("<I", socket.inet_aton(ip_str))[0]
                mac = (ctypes.c_ubyte * 6)()
                mac_len = ctypes.c_uint32(6)
                if SendARP(dest, 0, ctypes.byref(mac), ctypes.byref(mac_len)) == 0:
                    return ip_str, "-".join(f"{b:02x}" for b in mac)
                return None

            res = subprocess.run(["ipconfig"], capture_output=True, text=True, encoding="gbk", errors="replace")
            prefixes = set()
            for line in res.stdout.splitlines():
                if "IPv4" in line and ":" in line:
                    ip = line.split(":", 1)[1].strip()
                    if ip.startswith(("192.168.", "10.")):
                        prefixes.add(".".join(ip.split(".")[:3]))

            found = []
            for p in sorted(prefixes):
                with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
                    for item in ex.map(arp_one, [f"{p}.{i}" for i in range(1, 255)]):
                        if item:
                            found.append(item)

            for ip, mac in found:
                if mac.lower() == RDK_MAC_ADDR and _tcp_open(ip, port, 0.5):
                    return f"ws://{ip}:{port}"
            for ip, _ in found:
                if not ip.endswith((".1", ".231", ".232", ".220")) and _tcp_open(ip, port, 0.3):
                    return f"ws://{ip}:{port}"
            for ip, mac in found:
                if mac.lower() == RDK_MAC_ADDR:
                    return f"ws://{ip}:{port}"
        except Exception:
            pass

    for fallback in ("192.168.128.10", "192.168.27.219", "192.168.187.219"):
        if _tcp_open(fallback, port, 0.35):
            return f"ws://{fallback}:{port}"
    return f"ws://192.168.27.219:{port}"


def get_active_window_title() -> str:
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value or "Desktop"
    except Exception:
        return "Desktop"


def encode_jpeg_b64(img, size=(320, 180), quality=70) -> str:
    buf = io.BytesIO()
    img.resize(size).save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def capture_desktop_resized(size=(640, 360)):
    """Capture active desktop; returns None when Windows desktop is locked/UAC-protected."""
    try:
        return ImageGrab.grab().resize(size)
    except OSError:
        return None


async def send_forced_snapshot(ws, detector: ScreenChangeDetector, engine: ProactiveAgentEngine, win: str):
    shot = capture_desktop_resized((640, 360))
    if shot is None:
        return None
    arr = np.asarray(shot)
    ev = detector.process_frame(arr)
    if ev is None:
        ev = FrameEvent(
            frame_id=f"manual-{int(time.time())}",
            timestamp=time.time(),
            diff_ratio=0.05,
            sha256=hashlib.sha256(arr.tobytes()).hexdigest(),
            width=640,
            height=360,
        )
    prop = engine.evaluate_context(ev, win, now_ts=time.time() + engine.dedup_cooldown_sec + 1.0)
    if prop is None:
        return None
    await ws.send(json.dumps({
        "type": "proactive_proposal",
        "evidence_frame_id": prop.evidence_frame_id,
        "action_type": prop.action_type,
        "window_title": win,
        "diff_ratio": ev.diff_ratio,
        "title": prop.title,
        "summary": prop.summary,
        "thumb_b64": encode_jpeg_b64(shot, (640, 360), 75),
        "preview_b64": encode_jpeg_b64(shot, (320, 180), 68),
    }, ensure_ascii=False))
    return ev


async def run_session(ws_url: str):
    detector = ScreenChangeDetector(diff_threshold=0.02)
    engine = ProactiveAgentEngine()
    last_sent_event = None
    manual_privacy = False
    print(f"Connecting to AURA-X5 RDK X5 at {ws_url}...")

    async with websockets.connect(ws_url, max_size=4 * 1024 * 1024) as ws:
        print("Connected to RDK X5! Observing Windows desktop changes...")

        async def recv_events():
            nonlocal manual_privacy, last_sent_event
            async for msg in ws:
                data = json.loads(msg)
                mtype = data.get("type")
                if mtype == "decision":
                    res = engine.handle_physical_decision(data["decision"], data.get("proposal_id"))
                    print(f"[RDK X5 HARDWARE DECISION] {res}")
                    if data["decision"] == "approve":
                        act_type = data.get("action_type") or res.get("action_type") or "notify_only"
                        exec_status = execute_whitelisted_pc_action(act_type)
                        print(f"[PC ACTION] {act_type} -> {exec_status}")
                        if last_sent_event is not None:
                            await asyncio.sleep(0.45)
                            post_shot = capture_desktop_resized((640, 360))
                            after_ev = detector.process_frame(np.asarray(post_shot)) if post_shot is not None else None
                            ver = engine.verify_post_action(
                                res.get("proposal_id") or last_sent_event.frame_id,
                                last_sent_event.sha256,
                                after_ev,
                            )
                            await ws.send(json.dumps({"type": "post_action_result", **ver}, ensure_ascii=False))
                            print(f"[POST-ACTION VERIFICATION] {ver}")
                elif mtype == "host_command":
                    cmd = data.get("command")
                    win = get_active_window_title()
                    print(f"[RDK TOUCH COMMAND] {cmd} (win={win})")
                    if cmd == "toggle_privacy":
                        manual_privacy = not manual_privacy
                    elif cmd == "capture_now" and not manual_privacy:
                        ev = await send_forced_snapshot(ws, detector, engine, win)
                        if ev is not None:
                            last_sent_event = ev
                    elif cmd == "trigger_save":
                        print("[PC ACTION]", execute_whitelisted_pc_action("hid_ctrl_s"))
                    elif cmd == "trigger_lock":
                        print("[PC ACTION]", execute_whitelisted_pc_action("focus_break"))

        recv_task = asyncio.create_task(recv_events())
        last_hb = 0.0
        try:
            while True:
                win = get_active_window_title()
                shot = capture_desktop_resized((640, 360))
                shield = manual_privacy or engine.is_sensitive_window(win) or (shot is None)
                now = time.time()

                if shield:
                    if now - last_hb > 2.0:
                        last_hb = now
                        await ws.send(json.dumps({
                            "type": "host_heartbeat",
                            "window_title": "PRIVACY_REDACTED",
                            "privacy_shield": True,
                        }))
                    await asyncio.sleep(1.5)
                    continue

                ev = detector.process_frame(np.asarray(shot))
                if ev is not None:
                    prop = engine.evaluate_context(ev, win)
                    if prop is not None:
                        last_sent_event = ev
                        last_hb = now
                        await ws.send(json.dumps({
                            "type": "proactive_proposal",
                            "evidence_frame_id": prop.evidence_frame_id,
                            "action_type": prop.action_type,
                            "window_title": win,
                            "diff_ratio": ev.diff_ratio,
                            "title": prop.title,
                            "summary": prop.summary,
                            "thumb_b64": encode_jpeg_b64(shot, (640, 360), 75),
                            "preview_b64": encode_jpeg_b64(shot, (320, 180), 68),
                        }, ensure_ascii=False))
                        print(f"[PC -> RDK BPU] Sent {prop.proposal_id} ({win[:28]})")
                        await asyncio.sleep(1.5)
                        continue

                if now - last_hb >= 2.2:
                    last_hb = now
                    await ws.send(json.dumps({
                        "type": "host_heartbeat",
                        "window_title": win[:48],
                        "privacy_shield": False,
                        "preview_b64": encode_jpeg_b64(shot, (320, 180), 65),
                    }, ensure_ascii=False))
                await asyncio.sleep(1.2)
        finally:
            recv_task.cancel()


async def main():
    parser = argparse.ArgumentParser(description="AURA-X5 PC Host Live Agent")
    parser.add_argument("--host", default=None, help="Optional RDK X5 IP or ws:// URL (auto-discovers if omitted)")
    args = parser.parse_args()

    while True:
        ws_url = discover_rdk_ws_url(args.host)
        try:
            await run_session(ws_url)
        except Exception as exc:
            print(f"[RECONNECT] {ws_url} connection interrupted ({type(exc).__name__}: {exc}); retrying in 3s...")
            await asyncio.sleep(3.0)


if __name__ == "__main__":
    asyncio.run(main())

"""AURA-X5 PC Host Live Agent (Phase 1 Upgraded).

Auto-discovers RDK X5 on LAN (explicit --host / AURA_RDK_WS / SendARP MAC match),
streams Windows screen preview + VLM semantic proposals + persistent memories to RDK X5,
enforces local privacy firewall & 60s dedup cooldown, executes approved whitelisted actions
(clipboard copy / Ctrl+S / lock / DSH task dispatch), and verifies post-action changes.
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
from PIL import Image, ImageGrab
import websockets

try:
    import mss  # type: ignore
except ImportError:
    mss = None

if os.name == "nt":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # Per-Monitor DPI Aware for 1080p+4K dual screens
    except Exception:
        pass

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from host.paired_client import PairedBoardClient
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
    """Resolve RDK X5 WebSocket URL via explicit flag, env var, or Windows SendARP + MAC match."""
    if explicit_host:
        if explicit_host.startswith("ws://") or explicit_host.startswith("wss://"):
            return explicit_host
        return f"ws://{explicit_host}:{port}"

    env_url = os.environ.get("AURA_RDK_WS", "").strip()
    if env_url:
        return env_url

    env_host = os.environ.get("RDK_HOST", "").strip()
    if env_host:
        return f"ws://{env_host}:{port}"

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
            prefixes = []
            for line in res.stdout.splitlines():
                if "IPv4" in line and ":" in line:
                    ip = line.split(":", 1)[1].strip()
                    if ip.startswith("192.168."):
                        prefixes.insert(0, ".".join(ip.split(".")[:3]))
                    elif ip.startswith("10."):
                        prefixes.append(".".join(ip.split(".")[:3]))

            found = []
            for p in dict.fromkeys(prefixes):
                with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
                    for item in ex.map(arp_one, [f"{p}.{i}" for i in range(1, 255)]):
                        if item:
                            found.append(item)

            for ip, mac in found:
                if mac.lower() == RDK_MAC_ADDR and _tcp_open(ip, port, 0.5):
                    return f"ws://{ip}:{port}"
            for ip, mac in found:
                if mac.lower() == RDK_MAC_ADDR:
                    return f"ws://{ip}:{port}"
        except Exception:
            pass

    default_host = os.environ.get("RDK_HOST", "").strip()
    if not default_host:
        contract_path = Path(__file__).resolve().parents[2] / "contracts" / "aura-contract.json"
        try:
            default_host = json.loads(contract_path.read_text(encoding="utf-8")).get("network", {}).get("default_rdk_host", "")
        except (OSError, ValueError):
            default_host = ""
    default_host = default_host or "192.168.18.219"
    for fallback in dict.fromkeys((default_host, "192.168.128.10")):
        if _tcp_open(fallback, port, 0.35):
            return f"ws://{fallback}:{port}"
    return f"ws://{default_host}:{port}"


def get_active_window_info():
    """Return (window_title, hwnd) of current foreground window on Windows."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return (buf.value or "Desktop"), int(hwnd)
    except Exception:
        return "Desktop", 0


def get_active_window_title() -> str:
    title, _ = get_active_window_info()
    return title


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("rcMonitor", _RECT), ("rcWork", _RECT), ("dwFlags", ctypes.c_uint32)]


def get_active_monitor_rect(hwnd: int = 0):
    """Return (left, top, right, bottom) of the monitor hosting the foreground window (multi-monitor safe)."""
    if os.name != "nt":
        return None
    try:
        user32 = ctypes.windll.user32
        target_hwnd = hwnd or user32.GetForegroundWindow()
        MONITOR_DEFAULTTONEAREST = 2
        hmon = user32.MonitorFromWindow(ctypes.c_void_p(target_hwnd), MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return None
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if not user32.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(info)):
            return None
        r = info.rcMonitor
        return (int(r.left), int(r.top), int(r.right), int(r.bottom))
    except Exception:
        return None


def encode_jpeg_b64(img, size=(320, 180), quality=70) -> str:
    buf = io.BytesIO()
    img.resize(size).save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def capture_desktop_resized(size=(1280, 720), follow_active_monitor: bool = True, hwnd: int = 0):
    """Capture the active monitor across heterogeneous dual/multi-screen setups (1080p+4K).
    Uses `mss` as primary backend (immune to Pillow ImageGrab DPI/multi-monitor failures),
    falling back to PIL.ImageGrab only if mss is unavailable.
    """
    if mss is not None:
        try:
            with mss.mss() as sct:
                monitors = sct.monitors
                target = monitors[1] if len(monitors) > 1 else monitors[0]
                if follow_active_monitor and os.name == "nt" and len(monitors) > 2:
                    rect = get_active_monitor_rect(hwnd)
                    if rect is not None:
                        cx = (rect[0] + rect[2]) // 2
                        cy = (rect[1] + rect[3]) // 2
                        for m in monitors[1:]:
                            if m["left"] <= cx < m["left"] + m["width"] and m["top"] <= cy < m["top"] + m["height"]:
                                target = m
                                break
                raw = sct.grab(target)
                img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                if not img.getbbox():
                    # All-black frame (locked desktop / non-interactive sandbox session)
                    return None
                return img.resize(size)
        except Exception:
            pass
    try:
        return ImageGrab.grab(all_screens=True).resize(size)
    except OSError:
        return None


class ActiveWatchPolicy:
    """Hybrid trigger policy for dual-monitor & static-reading workflows:
    1. Initial baseline observation immediately on connect.
    2. Trigger on pixel diff OR active window/monitor switch.
    3. Trigger periodic static-dwell check (default 90s) even when screen stays still.
    """

    def __init__(self, dwell_interval_sec: float = 90.0):
        self.dwell_interval_sec = dwell_interval_sec
        self.initialized = False
        self.last_window_key = ""
        self.last_eval_ts = 0.0

    def decide_trigger(
        self,
        *,
        has_pixel_diff: bool,
        window_title: str,
        monitor_rect=None,
        now_ts: Optional[float] = None,
    ) -> Optional[str]:
        now = now_ts if now_ts is not None else time.time()
        wkey = f"{window_title[:48]}@{monitor_rect}"
        if not self.initialized:
            self.initialized = True
            self.last_window_key = wkey
            self.last_eval_ts = now
            return "initial_baseline"
        if wkey != self.last_window_key:
            self.last_window_key = wkey
            self.last_eval_ts = now
            return "window_or_monitor_switch"
        if has_pixel_diff:
            self.last_eval_ts = now
            return "pixel_diff"
        if (now - self.last_eval_ts) >= self.dwell_interval_sec:
            self.last_eval_ts = now
            return "static_dwell"
        return None


def _build_proposal_message(prop, ev: FrameEvent, shot, engine: ProactiveAgentEngine) -> dict:
    return {
        "type": "proactive_proposal",
        "proposal_id": prop.proposal_id,
        "evidence_frame_id": prop.evidence_frame_id,
        "action_type": prop.action_type,
        "action_label": prop.action_label,
        "window_title": prop.window_title,
        "diff_ratio": ev.diff_ratio,
        "title": prop.title,
        "summary": prop.summary,
        "scene": prop.scene,
        "memory_note": prop.memory_note,
        "pet_mood": prop.pet_mood,
        "dispatch_to_dsh": prop.dispatch_to_dsh,
        "provider": prop.provider,
        "memory_id": prop.memory_id,
        "memory_journal": engine.search_memories(limit=12),
        "thumb_b64": encode_jpeg_b64(shot, (640, 360), 75),
        "preview_b64": encode_jpeg_b64(shot, (320, 180), 68),
    }


async def send_forced_snapshot(paired_client: PairedBoardClient, detector: ScreenChangeDetector, engine: ProactiveAgentEngine, win: str):
    shot = capture_desktop_resized((1280, 720))
    if shot is None:
        return None
    small = shot.resize((640, 360))
    arr = np.asarray(small)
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
    vlm_b64 = encode_jpeg_b64(shot, (1280, 720), 78)
    prop = await asyncio.to_thread(
        engine.evaluate_context,
        ev,
        win,
        time.time() + engine.dedup_cooldown_sec + 1.0,
        vlm_b64,
    )
    if prop is None:
        return None
    msg = _build_proposal_message(prop, ev, small, engine)
    await asyncio.to_thread(paired_client.send_bridge, "proactive_proposal", msg)
    return ev


async def run_session(ws_url: str, paired_client: PairedBoardClient | None = None):
    detector = ScreenChangeDetector(diff_threshold=0.02)
    engine = ProactiveAgentEngine()
    bridge = paired_client or PairedBoardClient.from_pairing_file()
    last_sent_event = None
    manual_privacy = False
    print(
        f"Connecting to paired AURA-X5 at {bridge.endpoint} (read-only WS={ws_url}, "
        f"VLM configured={engine.vlm.is_configured}, model={engine.vlm.model})..."
    )

    async with websockets.connect(ws_url, max_size=4 * 1024 * 1024) as ws:
        print("Connected to RDK X5! All host writes use paired AES-256-GCM /api/bridge.")
        await asyncio.to_thread(
            bridge.send_bridge,
            "memory_sync",
            {
                "memory_journal": engine.search_memories(limit=12),
                "memory_stats": engine.memory.stats(),
            },
        )

        async def recv_events():
            nonlocal manual_privacy, last_sent_event
            async for msg in ws:
                data = json.loads(msg)
                mtype = data.get("type")
                if mtype == "decision":
                    res = engine.handle_physical_decision(data.get("decision"), data.get("proposal_id"))
                    if not res["verified"] or manual_privacy or engine.is_sensitive_window(get_active_window_title()):
                        continue
                    if res["decision"] == "approve":
                        act_type = res["action_type"]
                        before = last_sent_event
                        exec_status = execute_whitelisted_pc_action(
                            act_type,
                            clipboard_text=res["clipboard_text"],
                            dsh_task_prompt=res["dsh_task_prompt"],
                            proposal_id=res["proposal_id"],
                        )
                        print(f"[PC ACTION] {act_type} -> {exec_status}")
                        if before is not None and before.frame_id == res["evidence_frame_id"]:
                            await asyncio.sleep(0.45)
                            if manual_privacy or engine.is_sensitive_window(get_active_window_title()):
                                continue
                            post_shot = capture_desktop_resized((640, 360))
                            after_ev = detector.process_frame(np.asarray(post_shot)) if post_shot is not None else None
                            ver = engine.verify_post_action(
                                res["proposal_id"],
                                before.sha256,
                                after_ev,
                            )
                            ver["exec_status"] = exec_status
                            await asyncio.to_thread(bridge.send_bridge, "post_action_result", ver)
                            print(f"[POST-ACTION VERIFICATION] {ver}")
                elif mtype == "host_command":
                    cmd = data.get("command")
                    win = get_active_window_title()
                    print(f"[RDK TOUCH COMMAND] {cmd} (win={win})")
                    if cmd == "toggle_privacy":
                        manual_privacy = not manual_privacy
                    elif cmd == "capture_now" and not manual_privacy and not engine.is_sensitive_window(win):
                        ev = await send_forced_snapshot(bridge, detector, engine, win)
                        if ev is not None:
                            last_sent_event = ev
                    elif cmd == "search_memory":
                        query = data.get("query", "")
                        scene = data.get("scene", "")
                        entries = engine.search_memories(query=query, scene=scene, limit=15)
                        await asyncio.to_thread(
                            bridge.send_bridge,
                            "memory_sync",
                            {
                                "query": query,
                                "memory_journal": entries,
                                "memory_stats": engine.memory.stats(),
                            },
                        )

        recv_task = asyncio.create_task(recv_events())
        watch_policy = ActiveWatchPolicy(dwell_interval_sec=float(os.environ.get("AURA_DWELL_SEC", "90")))
        last_hb = 0.0
        was_private = False
        try:
            while True:
                win, hwnd = get_active_window_info()
                mon_rect = get_active_monitor_rect(hwnd)
                private = manual_privacy or engine.is_sensitive_window(win)
                shot_hd = None if private else capture_desktop_resized((1280, 720), follow_active_monitor=True, hwnd=hwnd)
                shield = private or shot_hd is None
                now = time.time()

                if shield:
                    was_private = True
                    engine.pending.clear()
                    if now - last_hb > 2.0:
                        last_hb = now
                        await asyncio.to_thread(
                            bridge.send_bridge,
                            "host_heartbeat",
                            {
                                "window_title": "PRIVACY_REDACTED",
                                "privacy_shield": True,
                                "pet_mood": "privacy",
                            },
                        )
                    await asyncio.sleep(1.5)
                    continue

                if was_private:
                    await asyncio.to_thread(bridge.send_bridge, "host_heartbeat", {"privacy_shield": False})
                    was_private = False
                shot = shot_hd.resize((640, 360))
                arr = np.asarray(shot)
                ev = detector.process_frame(arr)
                trigger = watch_policy.decide_trigger(
                    has_pixel_diff=(ev is not None),
                    window_title=win,
                    monitor_rect=mon_rect,
                    now_ts=now,
                )
                if trigger is not None:
                    if ev is None:
                        ev = FrameEvent(
                            frame_id=f"{trigger}-{int(now)}",
                            timestamp=now,
                            diff_ratio=0.0,
                            sha256=hashlib.sha256(arr.tobytes()).hexdigest(),
                            width=640,
                            height=360,
                        )
                    vlm_b64 = encode_jpeg_b64(shot_hd, (1280, 720), 78) if engine.vlm.is_configured else None
                    prop = await asyncio.to_thread(engine.evaluate_context, ev, win, now, vlm_b64)
                    if prop is not None:
                        last_sent_event = ev
                        last_hb = now
                        msg = _build_proposal_message(prop, ev, shot, engine)
                        msg["trigger_reason"] = trigger
                        await asyncio.to_thread(bridge.send_bridge, "proactive_proposal", msg)
                        print(f"[PC -> RDK Paired] Sent {prop.proposal_id} (trigger={trigger}, {prop.provider}, {win[:28]})")
                        await asyncio.sleep(1.5)
                        continue

                if now - last_hb >= 1.8:
                    last_hb = now
                    await asyncio.to_thread(
                        bridge.send_bridge,
                        "host_heartbeat",
                        {
                            "window_title": win[:48],
                            "privacy_shield": False,
                            "preview_b64": encode_jpeg_b64(shot, (320, 180), 68),
                        },
                    )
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

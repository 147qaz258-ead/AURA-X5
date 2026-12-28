"""AURA-X5 Unified Real-Time Hardware Telemetry Collector (RDK X5).

Reads 100% real system & sensor telemetry with minimal overhead so the desktop
dashboard can poll `/api/telemetry/live` at 3-4 Hz smoothly:
  - Per-core 8x Cortex-A55 CPU utilization from `/proc/stat` deltas
  - CPU clock frequency from cpufreq sysfs
  - BPU utilization (`ratio`) and frequency (`devfreq`) from `/sys/devices/system/bpu/bpu0`
  - SoC temperature, RAM (`/proc/meminfo`), Disk (`/`)
  - Cached board services liveness (refreshed every 3s)
  - Cached resident `dsh` central brain health (`127.0.0.1:3081/health`, refreshed every 2s)
  - Optional System 1 screen fast-filter health (`127.0.0.1:18083/health`, gently marked disabled if off)
  - Cached local-memory stats (`127.0.0.1:18082/health`, refreshed every 2s)
  - Real-time voice service status & 24-band FFT audio spectrum (`127.0.0.1:18081/status`)
  - SEN0202 MGC3130 3D electric-field trail & recent gesture events ring buffer
"""

from __future__ import annotations

from collections import deque
import glob
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
if __package__:
    from . import runtime_samples
else:
    import runtime_samples
from typing import Any, Deque
from urllib.parse import urlparse
import urllib.request

if __package__:
    from .agent_telemetry import load_secret
else:
    from agent_telemetry import load_secret


DEFAULT_DSH_HEALTH_URL = "http://127.0.0.1:3081/health"
DEFAULT_SYSTEM1_HEALTH_URL = "http://127.0.0.1:18083/health"

SERVICE_UNITS = (
    "aura-x5-hdmi",
    "aura-dsh",
    "aura-local-memory",
    "aura-x5-llm",
    "aura-voice",
    "aura-gesture",
)


def _derive_dsh_health_endpoint(dsh_wake_url: str | None = None) -> tuple[str, int]:
    raw = str(dsh_wake_url or os.environ.get("AURA_DSH_WAKE_URL") or "").strip()
    if raw:
        parsed = urlparse(raw)
        if parsed.scheme == "http" and parsed.hostname:
            port = int(parsed.port or 3081)
            return f"http://{parsed.hostname}:{port}/health", port
    raw_port = str(os.environ.get("AURA_DSH_WAKE_PORT") or "3081").strip()
    try:
        port = int(raw_port)
    except ValueError:
        port = 3081
    return f"http://127.0.0.1:{port}/health", port


def _resolve_system1_health_endpoint(system1_health_url: str | None = None) -> tuple[str, int]:
    raw = str(system1_health_url or os.environ.get("AURA_SYSTEM1_HEALTH_URL") or DEFAULT_SYSTEM1_HEALTH_URL).strip()
    parsed = urlparse(raw)
    port = int(parsed.port or 18083) if parsed.scheme in ("http", "https") and parsed.hostname else 18083
    return raw or DEFAULT_SYSTEM1_HEALTH_URL, port


def _read_proc_stat() -> dict[str, tuple[int, int]]:
    out: dict[str, tuple[int, int]] = {}
    try:
        for line in Path("/proc/stat").read_text(encoding="utf-8").splitlines():
            if not line.startswith("cpu"):
                break
            parts = line.split()
            name = parts[0]
            nums = [int(x) for x in parts[1:10]]
            total = sum(nums)
            idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
            out[name] = (total, idle)
    except OSError:
        pass
    return out


def _read_meminfo() -> dict[str, Any]:
    info: dict[str, int] = {}
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            toks = v.strip().split()
            if toks and toks[0].isdigit():
                info[k.strip()] = int(toks[0])  # KiB
    except OSError:
        return {"total_mb": 0, "used_mb": 0, "available_mb": 0, "cached_mb": 0, "pct": 0.0}
    total_kb = info.get("MemTotal", 0)
    avail_kb = info.get("MemAvailable", info.get("MemFree", 0))
    cached_kb = info.get("Cached", 0) + info.get("Buffers", 0)
    used_kb = max(0, total_kb - avail_kb)
    return {
        "total_mb": round(total_kb / 1024.0, 1),
        "used_mb": round(used_kb / 1024.0, 1),
        "available_mb": round(avail_kb / 1024.0, 1),
        "cached_mb": round(cached_kb / 1024.0, 1),
        "pct": round(100.0 * used_kb / max(total_kb, 1), 1),
    }


def _read_bpu_hw() -> dict[str, Any]:
    ratio = None
    freq_mhz = None
    try:
        r_txt = Path("/sys/devices/system/bpu/bpu0/ratio").read_text(encoding="utf-8").strip()
        if r_txt.isdigit():
            ratio = int(r_txt)
    except OSError:
        pass
    try:
        matches = glob.glob("/sys/devices/system/bpu/bpu0/devfreq/*/cur_freq")
        if matches:
            f_txt = Path(matches[0]).read_text(encoding="utf-8").strip()
            if f_txt.isdigit():
                freq_mhz = round(int(f_txt) / 1_000_000.0, 1)
    except OSError:
        pass
    return {"ratio_pct": ratio, "freq_mhz": freq_mhz}


def _read_cpu_freq_mhz() -> float | None:
    try:
        txt = Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq").read_text(encoding="utf-8").strip()
        if txt.isdigit():
            return round(int(txt) / 1000.0, 1)
    except OSError:
        pass
    return None


def _http_get_json(url: str, timeout: float = 0.6) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


class TelemetryCollector:
    """Thread-safe real-time telemetry aggregator for the AURA-X5 live dashboard."""

    def __init__(
        self,
        *,
        dsh_wake_url: str | None = None,
        system1_health_url: str | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._dsh_health_url, self._dsh_port = _derive_dsh_health_endpoint(dsh_wake_url)
        self._system1_health_url, self._system1_port = _resolve_system1_health_endpoint(system1_health_url)
        self._prev_cpu = _read_proc_stat()
        self._last_cpu_ts = time.monotonic()
        self._cpu_total_pct = 0.0
        self._cpu_cores_pct: list[float] = []

        self._services_cache: dict[str, bool] = {}
        self._services_ts = 0.0
        self._dsh_status = "stopped"

        self._dsh_health_cache: dict[str, Any] = {}
        self._dsh_health_ts = 0.0

        self._system1_cache: dict[str, Any] = {}
        self._system1_ts = 0.0

        self._local_mem_cache: dict[str, Any] = {}
        self._local_mem_ts = 0.0

        self._voice_cache: dict[str, Any] = {}
        self._voice_ts = 0.0

        # Real SEN0202 3D electric-field trajectory & recent gesture events
        self._efield_trail: Deque[dict[str, Any]] = deque(maxlen=28)
        self._efield_events: Deque[dict[str, Any]] = deque(maxlen=12)
        self._efield_touched: list[str] = []
        self._efield_airwheel: int = 0

    def record_gesture_event(self, ev: dict[str, Any]) -> None:
        topic = str(ev.get("topic") or "")
        if not topic.startswith("gesture"):
            return
        now = time.time()
        with self._lock:
            if topic == "gesture.position":
                x = float(ev.get("x", ev.get("nx", 0.5)))
                y = float(ev.get("y", ev.get("ny", 0.5)))
                z = float(ev.get("z", ev.get("nz", 1.0)))
                self._efield_trail.append({
                    "x": round(x, 3),
                    "y": round(y, 3),
                    "z": round(z, 3),
                    "ts": round(now, 3),
                })
                if isinstance(ev.get("touched"), list):
                    self._efield_touched = [str(t) for t in ev["touched"]]
                if ev.get("airwheel_angle") is not None:
                    self._efield_airwheel = int(ev["airwheel_angle"])
            else:
                kind = str(ev.get("kind") or topic.split(".", 1)[-1])
                if kind == "leave":
                    self._efield_touched = []
                elif kind.startswith("touch_"):
                    elec = kind.replace("touch_", "")
                    self._efield_touched = [elec]
                if ev.get("steps") is not None:
                    self._efield_airwheel = (self._efield_airwheel + int(ev["steps"])) % 32
                if kind not in ("ready",):
                    self._efield_events.appendleft({
                        "kind": kind,
                        "label": str(ev.get("label") or kind),
                        "ts": round(now, 2),
                        "degrees": ev.get("degrees"),
                    })

    def _sample_cpu(self) -> tuple[float, list[float]]:
        now = time.monotonic()
        if (now - self._last_cpu_ts) < 0.45 and self._cpu_cores_pct:
            return self._cpu_total_pct, list(self._cpu_cores_pct)
        cur = _read_proc_stat()
        prev = self._prev_cpu
        self._prev_cpu = cur
        self._last_cpu_ts = now

        def _pct(name: str) -> float | None:
            if name not in cur or name not in prev:
                return None
            dt = cur[name][0] - prev[name][0]
            di = cur[name][1] - prev[name][1]
            if dt <= 0:
                return None
            return round(max(0.0, min(100.0, 100.0 * (dt - di) / dt)), 1)

        total = _pct("cpu")
        cores = [_pct(f"cpu{i}") for i in range(16) if f"cpu{i}" in cur]
        self._cpu_total_pct = total
        self._cpu_cores_pct = cores
        return total, cores

    def sample_resident_dsh(self, *, service_active: bool = False, force: bool = False) -> dict[str, Any]:
        """Probe board-resident `dsh` loopback health endpoint (:3081/health)."""
        now = time.monotonic()
        if not force and self._dsh_health_cache and (now - self._dsh_health_ts) < 2.0:
            return dict(self._dsh_health_cache)
        data = _http_get_json(self._dsh_health_url, timeout=0.5)
        env_provider = load_secret("AURA_LLM_PROVIDER", "")
        env_model = load_secret("AURA_LLM_MODEL", "")
        if isinstance(data, dict) and data.get("ok") and data.get("resident", True):
            port = int(data.get("wake_port") or self._dsh_port)
            tools = [str(t) for t in (data.get("tools") or []) if isinstance(t, str)]
            snap: dict[str, Any] = {
                "ok": True,
                "online": True,
                "resident": True,
                "status": "resident_ready",
                "port": port,
                "agent_id": str(data.get("agent_id") or "aura-board-brain-main"),
                "body_base_url": str(data.get("body_base_url") or "http://127.0.0.1:18080"),
                "provider": str(data.get("provider") or env_provider),
                "model": str(data.get("model") or env_model),
                "tools": tools,
            }
        else:
            snap = {
                "ok": False,
                "online": False,
                "resident": False,
                "status": "starting" if service_active else "stopped",
                "port": self._dsh_port,
                "agent_id": "",
                "body_base_url": "http://127.0.0.1:18080",
                "provider": env_provider,
                "model": env_model,
                "tools": [],
            }
        self._dsh_status = str(snap["status"])
        self._dsh_health_cache = snap
        self._dsh_health_ts = now
        return dict(snap)

    def sample_system1_gate(self, *, force: bool = False) -> dict[str, Any]:
        """Probe optional System 1 screen fast-filter (:18083/health). Quietly marks disabled if absent."""
        now = time.monotonic()
        if not force and self._system1_cache and (now - self._system1_ts) < 2.0:
            return dict(self._system1_cache)
        data = _http_get_json(self._system1_health_url, timeout=0.4)
        if isinstance(data, dict) and data.get("ok"):
            snap: dict[str, Any] = {
                **data,
                "ok": True,
                "enabled": True,
                "online": True,
                "status": str(data.get("status") or "ready"),
                "port": int(data.get("port") or self._system1_port),
                "label": str(data.get("label") or "端侧看屏快筛就绪"),
            }
        else:
            snap = {
                "ok": False,
                "enabled": False,
                "online": False,
                "status": "disabled",
                "port": self._system1_port,
                "label": "未开启（直通中心大脑）",
            }
        self._system1_cache = snap
        self._system1_ts = now
        return dict(snap)

    def _sample_services(self) -> dict[str, bool]:
        now = time.monotonic()
        if self._services_cache and (now - self._services_ts) < 3.0:
            return dict(self._services_cache)
        out: dict[str, bool] = {}
        try:
            res = subprocess.run(
                ["systemctl", "is-active", *[f"{u}.service" for u in SERVICE_UNITS]],
                capture_output=True,
                text=True,
                timeout=2,
            )
            lines = res.stdout.splitlines()
            for idx, unit in enumerate(SERVICE_UNITS):
                out[unit] = idx < len(lines) and lines[idx].strip() == "active"
        except Exception:
            for unit in SERVICE_UNITS:
                out[unit] = False
        dsh_health = self.sample_resident_dsh(service_active=out.get("aura-dsh", False), force=True)
        # Ground-truth liveness from resident dsh :3081/health (never stale :3080).
        out["aura-dsh"] = bool(dsh_health.get("online"))
        self._services_cache = out
        self._services_ts = now
        return dict(out)

    def _sample_local_memory(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._local_mem_cache and (now - self._local_mem_ts) < 2.0:
            return dict(self._local_mem_cache)
        data = _http_get_json("http://127.0.0.1:18082/health", timeout=0.5)
        self._local_mem_cache = data if isinstance(data, dict) else {"ok": False}
        self._local_mem_ts = now
        return dict(self._local_mem_cache)

    def _sample_voice_status(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._voice_cache and (now - self._voice_ts) < 0.20:
            return dict(self._voice_cache)
        data = _http_get_json("http://127.0.0.1:18081/status", timeout=0.45)
        voice = (data or {}).get("voice") if isinstance(data, dict) else None
        self._voice_cache = voice if isinstance(voice, dict) else {}
        self._voice_ts = now
        return dict(self._voice_cache)

    def snapshot(
        self,
        *,
        state_dict: dict[str, Any],
        follow_status: dict[str, Any],
        soc_temp_c: float | None,
        proactive_proposals: list[dict[str, Any]],
    ) -> dict[str, Any]:
        with self._lock:
            cpu_total, cpu_cores = self._sample_cpu()
            trail = list(self._efield_trail)
            g_events = list(self._efield_events)
            touched = list(self._efield_touched)
            airwheel = self._efield_airwheel

        mem = _read_meminfo()
        bpu_hw = _read_bpu_hw()
        du = shutil.disk_usage("/")
        services = self._sample_services()
        dsh_health = self.sample_resident_dsh()
        system1_health = self.sample_system1_gate()
        local_mem = self._sample_local_memory()
        voice_live = self._sample_voice_status()

        gesture_st = state_dict.get("gesture") or {}
        gaze = gesture_st.get("gaze") or {}
        voice_st = state_dict.get("voice") or {}
        edge_ai = state_dict.get("edge_ai") or {}
        spec = voice_live.get("spectrum") or {}

        pending_cnt = sum(1 for p in proactive_proposals if p.get("status") == "pending_approval")

        return {
            "ok": True,
            "ts": round(time.time(), 3),
            "samples": runtime_samples.snapshot() if not (state_dict.get("privacy_shield") or state_dict.get("kill_latched")) else {},
            "compute": {
                "cpu_total_pct": cpu_total,
                "cpu_cores_pct": cpu_cores,
                "cpu_freq_mhz": _read_cpu_freq_mhz(),
                "soc_temp_c": soc_temp_c,
                "bpu_ratio_pct": bpu_hw["ratio_pct"],
                "bpu_freq_mhz": bpu_hw["freq_mhz"],
                "bpu_model": state_dict.get("bpu_model") or "NONE",
                "bpu_fps": state_dict.get("bpu_fps"),
                "bpu_ms": state_dict.get("bpu_ms"),
                "ram": mem,
                "disk": {
                    "total_gb": round(du.total / (1024 ** 3), 2),
                    "used_gb": round(du.used / (1024 ** 3), 2),
                    "free_gb": round(du.free / (1024 ** 3), 2),
                    "pct": round(100.0 * du.used / max(du.total, 1), 1),
                },
            },
            "services": services,
            "camera": {
                "overlay": follow_status.get("overlay"),
                "pose": follow_status.get("pose"),
                "processed_frames": follow_status.get("processed_frames"),
                "detect_ms": follow_status.get("detect_ms"),
                "stream_path": "/follow/stream",
                "snapshot_path": "/follow/snapshot.jpg",
                "mode": follow_status.get("mode"),
                "uptime_s": follow_status.get("uptime_s"),
                "camera": follow_status.get("camera") or {},
                "control": state_dict.get("camera_control") or {},
                "detector": follow_status.get("detector") or {},
                "tracker": follow_status.get("tracker") or {},
                "controller": follow_status.get("controller") or {},
                "servo": follow_status.get("servo") or {"angle": state_dict.get("turntable_angle")},
                "user_present": state_dict.get("user_present"),
            },
            "efield": {
                "online": bool(gesture_st.get("online")),
                "sensor": "SEN0202 (MGC3130 3D E-Field)",
                "hand_present": bool(gesture_st.get("hand_present", False)),
                "x": float(gaze.get("x", 0.5)),
                "y": float(gaze.get("y", 0.5)),
                "z": float(gaze.get("z", 1.0)),
                "active": bool(gaze.get("active", False)),
                "touched": touched,
                "airwheel_angle": airwheel,
                "last_kind": gesture_st.get("last_kind") or "idle",
                "last_label": gesture_st.get("last_label") or "待机监听电场",
                "last_ts": gesture_st.get("last_ts"),
                "warning": gesture_st.get("warning") or "",
                "trail": trail,
                "recent_events": g_events,
            },
            "audio": {
                "online": bool(voice_live) or bool(voice_st.get("online", False)),
                "state": voice_live.get("state") or voice_st.get("state") or "OFFLINE",
                "muted": bool(voice_live.get("muted", voice_st.get("muted", False))),
                "volume": voice_live.get("volume", voice_st.get("volume", 0)),
                "volume_pct": ((voice_live.get("mixer") or {}).get("DAC") or {}).get("percent"),
                "profile": voice_live.get("profile") or voice_st.get("profile") or "",
                "wake_mode": voice_live.get("wake_mode") or "",
                "gain": voice_live.get("gain"),
                "floor_raw": voice_live.get("floor_raw"),
                "energy": voice_st.get("energy", 0.0),
                "energy_mode": voice_st.get("energy_mode", "ambient"),
                "sample_rate": spec.get("sample_rate", 16000),
                "bands": spec.get("bands") or [],
                "band_hz": spec.get("band_hz") or [],
                "peak_hz": spec.get("peak_hz", 0),
                "rms": spec.get("rms", 0.0),
                "db": spec.get("db", -60.0),
                "speaking": bool(spec.get("speaking", False)),
                "spectrum_ts": spec.get("ts"),
                "last_transcript": voice_live.get("last_transcript") or voice_st.get("last_user_text") or "",
                "last_reply": voice_live.get("last_reply") or voice_st.get("last_assistant_text") or "",
                "agent_backends": voice_live.get("agent_backends") or {},
            },
            "servo": {
                "angle": state_dict.get("turntable_angle"),
                "mode": follow_status.get("mode"),
            },
            "ai_modules": {
                "local_memory": local_mem,
                "offline_ocr_ready": bool(edge_ai.get("offline_ocr_ready", False)),
                "last_ocr_ms": edge_ai.get("last_ocr_ms"),
                "last_ocr_preview": "•••" if edge_ai.get("last_ocr_preview") else "",
                "analyzing": state_dict.get("analyzing") or {},
                "proactive_pending": pending_cnt,
                "proactive_total": len(proactive_proposals),
                "dsh_port": int(dsh_health.get("port") or self._dsh_port),
                "dsh_active": bool(dsh_health.get("online")),
                "dsh_status": str(dsh_health.get("status") or self._dsh_status),
                "resident_dsh": dsh_health,
                "system1_gate": system1_health,
                "privacy_shield": bool(state_dict.get("privacy_shield", False)),
                "kill_latched": bool(state_dict.get("kill_latched", False)),
            },
        }

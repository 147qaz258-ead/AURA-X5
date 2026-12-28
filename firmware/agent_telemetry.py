"""AURA-X5 Unified Agent Telemetry, Model Pool Config, and Autonomous Wakeup Scheduler.

Design principles (No hidden fallbacks, full white-box visibility):
  1. ModelPoolConfig: single source of truth for local small model, cloud LLM, vision model,
     and memory agent configuration. Default primary chat model is `local_qwen` so the user
     can directly observe whether the local model autonomously calls tools or delegates to
     the cloud LLM, and switch models live from the console.
  2. AgentEventStream: thread-safe unified white-box event bus recording every voice gate,
     prompt/context/memory recall, raw model output, tool call, delegation, memory ingestion
     (with optional real thumbnail), memory consolidation, wakeup trigger, and servo trace.
  3. WakeupScheduler: persistent autonomous timer tool allowing the agent to schedule its own
     future wakeups (e.g. check status, report progress, consolidate memory) without rigid cron.
"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable, Dict, List, Optional
import uuid

DEFAULT_DATA_DIR = Path(os.environ.get("AURA_AGENT_DATA_DIR", "/opt/aura_x5/data"))
DEFAULT_ENV_FILES = (
    os.environ.get("AURA_ENV_FILE", ""),
    "/etc/aura.env",
    str(Path.home() / ".local" / "state" / "aura_x5" / ".env"),
)


def _local_tz() -> timezone | Any:
    raw_offset = os.environ.get("AURA_TZ_OFFSET_MINUTES", "").strip()
    if raw_offset:
        try:
            mins = int(raw_offset)
            if -720 <= mins <= 840:
                return timezone(timedelta(minutes=mins))
        except ValueError:
            pass
    return datetime.now().astimezone().tzinfo or timezone(timedelta(hours=8))


def now_iso() -> str:
    return datetime.now(_local_tz()).isoformat(timespec="seconds")


def now_hms_ms() -> str:
    return datetime.now(_local_tz()).strftime("%H:%M:%S.%f")[:-3]


def load_secret(name: str, default: str = "") -> str:
    val = os.environ.get(name, "").strip()
    if val:
        return val
    for path in DEFAULT_ENV_FILES:
        if not path or not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                for raw in fh:
                    line = raw.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    if k.strip() == name:
                        cleaned = v.strip().strip("'\"")
                        if cleaned:
                            return cleaned
        except OSError:
            continue
    return default


def save_secret(name: str, value: str) -> str:
    """Persist an API key to process env and the writable env file without logging it."""
    clean_name = str(name or "").strip()
    clean_val = str(value or "").strip()
    if not clean_name or not clean_val:
        raise ValueError("secret name and value are required")
    os.environ[clean_name] = clean_val
    candidates = [p for p in DEFAULT_ENV_FILES if p]
    for path in candidates:
        p = Path(path)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            lines = p.read_text(encoding="utf-8", errors="ignore").splitlines() if p.is_file() else []
            updated = False
            out_lines: List[str] = []
            for ln in lines:
                if ln.strip().startswith(f"{clean_name}="):
                    out_lines.append(f"{clean_name}={clean_val}")
                    updated = True
                else:
                    out_lines.append(ln)
            if not updated:
                out_lines.append(f"{clean_name}={clean_val}")
            p.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
            return str(p)
        except OSError:
            continue
    return "process_env_only"


def _safe_data_dir(preferred: Path) -> Path:
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        return preferred
    except OSError:
        fallback = Path.home() / ".local" / "state" / "aura_x5"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


# ==============================================================================
# 1. Unified Model Pool Config
# ==============================================================================

DEFAULT_MODEL_CONFIG: Dict[str, Any] = {
    # Primary conversational front-line model slot: "cloud_llm" | "local_qwen"
    # Vendor-agnostic: configure any OpenAI-compatible base_url, model, and api_key_env via env or runtime UI.
    "primary_chat_model": "cloud_llm",
    "local_qwen": {
        "label": "本地模型",
        "base_url": os.environ.get("AURA_LOCAL_LLM_URL", "http://127.0.0.1:18082/v1/chat/completions"),
        "model": os.environ.get("AURA_LOCAL_LLM_MODEL", ""),
        "transport": os.environ.get("AURA_LOCAL_LLM_TRANSPORT", "openai_http"),
        "temperature": 0.2,
        "max_tokens": 256,
    },
    "cloud_llm": {
        "label": "云端大模型",
        "base_url": os.environ.get("AURA_CLOUD_LLM_URL", ""),
        "model": os.environ.get("AURA_CLOUD_LLM_MODEL", ""),
        "api_key_env": os.environ.get("AURA_CLOUD_API_KEY_ENV", "AURA_CLOUD_API_KEY"),
        "temperature": 0.3,
        "max_tokens": 768,
    },
    "vision_llm": {
        "label": "视觉模型",
        "base_url": os.environ.get("AURA_VISION_LLM_URL", ""),
        "model": os.environ.get("AURA_VISION_LLM_MODEL", ""),
        "api_key_env": os.environ.get("AURA_VISION_API_KEY_ENV", "AURA_VISION_API_KEY"),
    },
    "memory_agent": {
        "label": "记忆服务",
        "service_url": os.environ.get("AURA_LOCAL_MEM_URL", "http://127.0.0.1:18082"),
        "auto_consolidate_minutes": 60,
    },
    # When False, hard-coded state-machine servo choreography is disabled so the servo only
    # moves on explicit agent tool calls, user commands, or explicit face-follow mode.
    "auto_servo_choreography": False,
    # Camera control ownership policy:
    # - "agent_only" (default): camera stays in low-power standby until the Agent wakes/uses it
    # - "always_on": continuous live streaming while Agent retains full camera tool authority
    "camera_control_policy": os.environ.get("AURA_CAMERA_POLICY", "agent_only"),
    # Central brain emergent proactive reflection settings (configured from PC Console)
    "proactive_pulse_enabled": True,
    "proactive_pulse_interval_min": 15,
}


class ModelPoolConfig:
    """Persistent runtime configuration for all models & autonomy policies."""

    def __init__(self, path: Optional[Path] = None) -> None:
        base = _safe_data_dir(DEFAULT_DATA_DIR) if path is None else path.parent
        self.path = path or (base / "agent_models.json")
        self._lock = threading.RLock()
        self._data: Dict[str, Any] = json.loads(json.dumps(DEFAULT_MODEL_CONFIG))
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                self._deep_merge(self._data, saved)
        except (OSError, ValueError):
            pass

    @classmethod
    def _deep_merge(cls, target: Dict[str, Any], patch: Dict[str, Any]) -> None:
        for k, v in patch.items():
            if k in ("api_key", "secret"):
                # Never persist raw secrets into plain JSON config.
                continue
            if isinstance(v, dict) and isinstance(target.get(k), dict):
                cls._deep_merge(target[k], v)
            else:
                target[k] = v

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

    def get(self) -> Dict[str, Any]:
        with self._lock:
            snap = json.loads(json.dumps(self._data))
            cloud_env = str(snap["cloud_llm"].get("api_key_env") or "AURA_CLOUD_API_KEY")
            vision_env = str(snap["vision_llm"].get("api_key_env") or "AURA_VISION_API_KEY")
            snap["cloud_llm"]["api_key_configured"] = bool(load_secret(cloud_env))
            snap["vision_llm"]["api_key_configured"] = bool(load_secret(vision_env))
            return snap

    def update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            if "primary_chat_model" in patch:
                mode = str(patch["primary_chat_model"]).strip()
                if mode not in ("local_qwen", "cloud_llm"):
                    raise ValueError("primary_chat_model must be 'local_qwen' or 'cloud_llm'")
            if "camera_control_policy" in patch:
                pol = str(patch["camera_control_policy"]).strip().lower()
                if pol not in ("agent_only", "always_on"):
                    raise ValueError("camera_control_policy must be 'agent_only' or 'always_on'")
                patch = dict(patch)
                patch["camera_control_policy"] = pol
            self._deep_merge(self._data, patch)
            self._save()
            return self.get()


# ==============================================================================
# 2. Unified White-Box Agent Event Stream
# ==============================================================================

@dataclass
class AgentEvent:
    seq: int
    ts: float
    time: str
    agent: str
    kind: str
    summary: str
    status: str = "ok"  # ok | running | blocked | error | skipped
    detail: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class AgentEventStream:
    """In-memory ring buffer + optional JSONL persistence + live listener fan-out."""

    def __init__(self, maxlen: int = 300, log_path: Optional[Path] = None) -> None:
        self._lock = threading.RLock()
        self._events: deque[AgentEvent] = deque(maxlen=maxlen)
        self._chat_turns: deque[Dict[str, Any]] = deque(maxlen=100)
        self._listeners: List[Callable[[Dict[str, Any]], None]] = []
        self._seq = 0
        self._log_path = log_path
        if self._log_path is not None:
            try:
                self._log_path.parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                self._log_path = None

    def add_listener(self, cb: Callable[[Dict[str, Any]], None]) -> None:
        with self._lock:
            if cb not in self._listeners:
                self._listeners.append(cb)

    def remove_listener(self, cb: Callable[[Dict[str, Any]], None]) -> None:
        with self._lock:
            if cb in self._listeners:
                self._listeners.remove(cb)

    def emit(
        self,
        agent: str,
        kind: str,
        summary: str,
        *,
        status: str = "ok",
        detail: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            self._seq += 1
            ev = AgentEvent(
                seq=self._seq,
                ts=round(time.time(), 3),
                time=now_hms_ms(),
                agent=str(agent),
                kind=str(kind),
                summary=str(summary)[:240],
                status=str(status),
                detail=dict(detail or {}),
            )
            payload = ev.to_dict()
            self._events.append(ev)
            listeners = list(self._listeners)
            if self._log_path is not None:
                try:
                    # Strip heavy base64 thumbnails before writing JSONL disk log
                    disk_payload = json.loads(json.dumps(payload))
                    if isinstance(disk_payload.get("detail"), dict) and "thumbnail_b64" in disk_payload["detail"]:
                        disk_payload["detail"]["thumbnail_b64"] = f"<omitted {len(str(disk_payload['detail']['thumbnail_b64']))} chars>"
                    with self._log_path.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(disk_payload, ensure_ascii=False) + "\n")
                except OSError:
                    pass

        for cb in listeners:
            try:
                cb(payload)
            except Exception:
                pass
        return payload

    def record_chat_turn(self, turn: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            item = dict(turn)
            item.setdefault("id", f"turn-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}")
            item.setdefault("ts", round(time.time(), 3))
            item.setdefault("time", now_hms_ms())
            self._chat_turns.append(item)
            return item

    def recent_events(self, *, limit: int = 80, since_seq: int = 0, agent: str = "", kind: str = "") -> List[Dict[str, Any]]:
        with self._lock:
            items = [e.to_dict() for e in self._events if e.seq > since_seq]
        if agent:
            items = [i for i in items if i["agent"] == agent]
        if kind:
            items = [i for i in items if i["kind"] == kind]
        return items[-max(1, min(300, limit)) :]

    def recent_turns(self, limit: int = 40) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._chat_turns)[-max(1, min(100, limit)) :]

    def latest_seq(self) -> int:
        with self._lock:
            return self._seq

    def active_workers_snapshot(self) -> Dict[str, Any]:
        """Summarize each board station's latest real activity for the white-box spatial map."""
        with self._lock:
            events = list(self._events)
        now = time.time()
        stations: Dict[str, Dict[str, Any]] = {
            "resident_dsh": {
                "id": "resident_dsh",
                "label": "常驻中心大脑 (dsh)",
                "state": "idle",
                "last_summary": "等待信号唤醒",
                "last_ts": 0.0,
                "detail": {},
            },
            "system1_gate": {
                "id": "system1_gate",
                "label": "端侧看屏快筛 (System 1)",
                "state": "idle",
                "last_summary": "未开启（直通中心大脑）",
                "last_ts": 0.0,
                "detail": {},
            },
            "memory_agent": {
                "id": "memory_agent",
                "label": "记忆工坊",
                "state": "idle",
                "last_summary": "等待输入",
                "last_ts": 0.0,
                "detail": {},
            },
            "camera_controller": {
                "id": "camera_controller",
                "label": "视觉感知眼",
                "state": "idle",
                "last_summary": "休眠省电（智能体按需唤醒）",
                "last_ts": 0.0,
                "detail": {},
            },
            "servo_controller": {
                "id": "servo_controller",
                "label": "舵机与朝向云台",
                "state": "idle",
                "last_summary": "静止待命",
                "last_ts": 0.0,
                "detail": {},
            },
            "scheduler": {
                "id": "scheduler",
                "label": "自唤醒钟楼",
                "state": "idle",
                "last_summary": "暂无定时唤醒",
                "last_ts": 0.0,
                "detail": {},
            },
        }
        dynamic_agents: Dict[str, Dict[str, Any]] = {}
        for ev in events:
            age = now - ev.ts
            active = age <= 12.0 or ev.status == "running"
            target = stations.get(ev.agent)
            if target is None and ev.agent.startswith("subagent:"):
                target = dynamic_agents.setdefault(
                    ev.agent,
                    {"id": ev.agent, "label": ev.agent.replace("subagent:", "子智能体 · "), "state": "idle", "last_summary": "", "last_ts": 0.0, "detail": {}},
                )
            if target is not None:
                target["last_summary"] = ev.summary
                target["last_ts"] = ev.ts
                target["last_kind"] = ev.kind
                target["status"] = ev.status
                target["state"] = "error" if ev.status == "error" else ("active" if active else "idle")
                target["detail"] = ev.detail
        return {
            "seq": self._seq,
            "stations": list(stations.values()),
            "dynamic_agents": list(dynamic_agents.values())[-6:],
        }


# ==============================================================================
# 3. Autonomous Wakeup Scheduler Tool
# ==============================================================================

@dataclass
class WakeupJob:
    id: str
    goal: str
    context: str
    trigger_at_ts: float
    trigger_at_iso: str
    created_at_iso: str
    created_by: str = "resident_dsh"
    repeat_interval_s: int = 0
    status: str = "scheduled"  # scheduled | fired | cancelled | failed
    last_result: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["remaining_s"] = max(0, int(round(self.trigger_at_ts - time.time()))) if self.status == "scheduled" else 0
        return d


class WakeupScheduler:
    """Allows the agent to set its own future wakeups and execute proactive check-ins."""

    def __init__(
        self,
        *,
        store_path: Optional[Path] = None,
        event_stream: Optional[AgentEventStream] = None,
        on_fire: Optional[Callable[[WakeupJob], str]] = None,
    ) -> None:
        base = _safe_data_dir(DEFAULT_DATA_DIR) if store_path is None else store_path.parent
        self.store_path = store_path or (base / "agent_wakeups.json")
        self.events = event_stream
        self._on_fire = on_fire
        self._lock = threading.RLock()
        self._jobs: Dict[str, WakeupJob] = {}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._load()

    def set_on_fire(self, cb: Callable[[WakeupJob], str]) -> None:
        self._on_fire = cb

    def _load(self) -> None:
        if not self.store_path.is_file():
            return
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict) and item.get("id"):
                        job = WakeupJob(
                            id=str(item["id"]),
                            goal=str(item.get("goal") or ""),
                            context=str(item.get("context") or ""),
                            trigger_at_ts=float(item.get("trigger_at_ts") or 0.0),
                            trigger_at_iso=str(item.get("trigger_at_iso") or ""),
                            created_at_iso=str(item.get("created_at_iso") or now_iso()),
                            created_by=str(item.get("created_by") or "orchestrator"),
                            repeat_interval_s=int(item.get("repeat_interval_s") or 0),
                            status=str(item.get("status") or "scheduled"),
                            last_result=str(item.get("last_result") or ""),
                        )
                        self._jobs[job.id] = job
        except (OSError, ValueError):
            pass

    def _save(self) -> None:
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            data = [asdict(j) for j in list(self._jobs.values())[-80:]]
            tmp = self.store_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.store_path)
        except OSError:
            pass

    def schedule(
        self,
        *,
        goal: str,
        after_seconds: Optional[float] = None,
        trigger_at: Optional[str] = None,
        context: str = "",
        created_by: str = "resident_dsh",
        repeat_interval_s: int = 0,
    ) -> Dict[str, Any]:
        clean_goal = str(goal or "").strip()
        if not clean_goal:
            raise ValueError("wakeup goal is required")
        now_ts = time.time()
        if after_seconds is not None:
            delay = max(1.0, min(7 * 86400.0, float(after_seconds)))
            target_ts = now_ts + delay
        elif trigger_at:
            dt = datetime.fromisoformat(str(trigger_at).strip())
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=_local_tz())
            target_ts = dt.timestamp()
            if target_ts < now_ts + 1.0:
                raise ValueError("trigger_at must be in the future")
        else:
            raise ValueError("either after_seconds or trigger_at is required")

        target_iso = datetime.fromtimestamp(target_ts, tz=_local_tz()).isoformat(timespec="seconds")
        job = WakeupJob(
            id=f"wake-{int(now_ts)}-{uuid.uuid4().hex[:6]}",
            goal=clean_goal[:240],
            context=str(context or "")[:400],
            trigger_at_ts=target_ts,
            trigger_at_iso=target_iso,
            created_at_iso=now_iso(),
            created_by=created_by,
            repeat_interval_s=max(0, int(repeat_interval_s or 0)),
            status="scheduled",
        )
        with self._lock:
            self._jobs[job.id] = job
            self._save()
        out = job.to_dict()
        if self.events:
            self.events.emit(
                "scheduler",
                "wakeup_scheduled",
                f"已设定自主唤醒 ({out['remaining_s']}s 后): {job.goal}",
                detail=out,
            )
        return out

    def cancel(self, wakeup_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(wakeup_id)
            if not job or job.status != "scheduled":
                return False
            job.status = "cancelled"
            self._save()
        if self.events:
            self.events.emit("scheduler", "wakeup_cancelled", f"已取消自主唤醒: {job.goal}", detail=job.to_dict())
        return True

    def list_jobs(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self._lock:
            ordered = sorted(self._jobs.values(), key=lambda j: (j.status != "scheduled", j.trigger_at_ts))
            return [j.to_dict() for j in ordered[:limit]]

    def tick_once(self, now_ts: Optional[float] = None) -> List[Dict[str, Any]]:
        now = time.time() if now_ts is None else now_ts
        due: List[WakeupJob] = []
        with self._lock:
            for job in self._jobs.values():
                if job.status == "scheduled" and job.trigger_at_ts <= now:
                    job.status = "fired"
                    due.append(job)
            if due:
                self._save()

        results: List[Dict[str, Any]] = []
        for job in due:
            if self.events:
                self.events.emit("scheduler", "wakeup_fired", f"自主唤醒触发: {job.goal}", status="running", detail=job.to_dict())
            result_text = ""
            ok = True
            if self._on_fire is not None:
                try:
                    result_text = str(self._on_fire(job) or "")
                except Exception as exc:
                    ok = False
                    result_text = f"{type(exc).__name__}: {exc}"
            with self._lock:
                job.last_result = result_text[:400]
                job.status = "fired" if ok else "failed"
                if ok and job.repeat_interval_s >= 30:
                    next_ts = now + job.repeat_interval_s
                    nxt = WakeupJob(
                        id=f"wake-{int(now)}-{uuid.uuid4().hex[:6]}",
                        goal=job.goal,
                        context=job.context,
                        trigger_at_ts=next_ts,
                        trigger_at_iso=datetime.fromtimestamp(next_ts, tz=_local_tz()).isoformat(timespec="seconds"),
                        created_at_iso=now_iso(),
                        created_by=job.created_by,
                        repeat_interval_s=job.repeat_interval_s,
                        status="scheduled",
                    )
                    self._jobs[nxt.id] = nxt
                self._save()
            if self.events:
                self.events.emit(
                    "scheduler",
                    "wakeup_completed" if ok else "wakeup_failed",
                    f"自主唤醒执行{'完成' if ok else '失败'}: {job.goal}",
                    status="ok" if ok else "error",
                    detail={**job.to_dict(), "result": result_text[:300]},
                )
            results.append(job.to_dict())
        return results

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()

        def _loop() -> None:
            while not self._stop.is_set():
                try:
                    self.tick_once()
                except Exception:
                    pass
                self._stop.wait(1.0)

        self._thread = threading.Thread(target=_loop, name="aura-wakeup-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


# ==============================================================================
# 4. Persistent Dispatched Worker Tasks & Deliverables Store
# ==============================================================================

@dataclass
class AgentTaskRecord:
    id: str
    role: str
    goal: str
    status: str  # running | done | error
    created_at: str
    completed_at: str = ""
    caller_tier: str = "cloud_llm"
    need_pc_control: bool = False
    memories_used: int = 0
    summary: str = ""
    deliverable: str = ""
    error: str = ""
    proactive_announced: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class AgentTaskStore:
    """Thread-safe persistent store for real subagent/worker tasks and deliverables."""

    def __init__(self, path: Optional[Path] = None) -> None:
        base = _safe_data_dir(DEFAULT_DATA_DIR) if path is None else path.parent
        self.path = path or (base / "agent_tasks.json")
        self._lock = threading.RLock()
        self._tasks: List[AgentTaskRecord] = []
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                self._tasks = [AgentTaskRecord(**item) for item in raw[-40:] if isinstance(item, dict) and item.get("id")]
        except (OSError, ValueError, TypeError):
            pass

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps([t.to_dict() for t in self._tasks[-40:]], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp.replace(self.path)
        except OSError:
            pass

    def create(
        self,
        *,
        role: str,
        goal: str,
        caller_tier: str = "cloud_llm",
        need_pc_control: bool = False,
        memories_used: int = 0,
    ) -> Dict[str, Any]:
        rec = AgentTaskRecord(
            id=f"task-{int(time.time())}-{uuid.uuid4().hex[:6]}",
            role=role,
            goal=goal,
            status="running",
            created_at=now_iso(),
            caller_tier=caller_tier,
            need_pc_control=need_pc_control,
            memories_used=memories_used,
        )
        with self._lock:
            self._tasks.append(rec)
            self._tasks = self._tasks[-40:]
            self._save()
        return rec.to_dict()

    def finish(
        self,
        task_id: str,
        *,
        ok: bool,
        summary: str = "",
        deliverable: str = "",
        error: str = "",
        memories_used: Optional[int] = None,
        proactive_announced: bool = False,
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            for rec in reversed(self._tasks):
                if rec.id == task_id:
                    rec.status = "done" if ok else "error"
                    rec.completed_at = now_iso()
                    rec.summary = summary[:240]
                    rec.deliverable = deliverable[:4000]
                    rec.error = error[:400]
                    if memories_used is not None:
                        rec.memories_used = int(memories_used)
                    rec.proactive_announced = bool(proactive_announced)
                    self._save()
                    return rec.to_dict()
        return None

    def list_tasks(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            return [t.to_dict() for t in reversed(self._tasks[-max(1, limit) :])]


# Shared process singletons (safe to import across board modules)
SHARED_MODEL_CONFIG = ModelPoolConfig()
SHARED_EVENT_STREAM = AgentEventStream(
    maxlen=300,
    log_path=_safe_data_dir(DEFAULT_DATA_DIR) / "agent_events.jsonl",
)
SHARED_WAKEUP_SCHEDULER = WakeupScheduler(event_stream=SHARED_EVENT_STREAM)
SHARED_TASK_STORE = AgentTaskStore()

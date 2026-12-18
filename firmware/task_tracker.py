"""AURA-X5 Long-Running Task Session Tracker & Periodic Rollup Engine.

Runs on the RDK X5 board to bridge single-frame screen observations into coherent
multi-window work sessions:
  1. Aggregates consecutive MEMORY_SILENT / TASK_OR_ERROR frames by project/topic/app.
  2. Triggers periodic silent rollups (default every 20 minutes) into board-side
     `aura-local-memory` so fragmented screen captures become clean long-term memories.
  3. Detects "stuck on error" patterns (same error signature >= 3 times within 3 minutes)
     and returns an immediate proactive escalation so 7-inch screen can offer DSH help.
  4. Provides recent 30-minute work session context for board-hosted DSH tasks.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any, Callable, Optional
import uuid


ERROR_SIG_RE = re.compile(
    r"(error\[e\d+\]|[A-Za-z]+Error:\s*[^;\n]{4,38}|errno\s+\d+|bus error|timeout|连接失败|编译失败)",
    re.IGNORECASE,
)

TOPIC_STOPWORDS = {"the", "and", "for", "with", "from", "http", "https", "exe", "window", "chrome", "edge"}


def _extract_topic_key(window_title: str, process_name: str, ocr_text: str) -> str:
    title = str(window_title or "").strip()
    if title:
        # Strip trailing app suffixes like " - Visual Studio Code" or " - Google Chrome"
        head = re.split(r"\s+[-—|]\s+", title)[0].strip()
        if len(head) >= 2:
            return head[:42]
    proc = re.sub(r"\.exe$", "", str(process_name or "").strip(), flags=re.I)
    if proc:
        return proc[:32]
    words = [w for w in re.findall(r"[A-Za-z0-9_\u4e00-\u9fff]{2,16}", ocr_text) if w.lower() not in TOPIC_STOPWORDS]
    return (words[0] if words else "日常工作")[:32]


def _extract_error_signature(text: str) -> str:
    m = ERROR_SIG_RE.search(text or "")
    if not m:
        return ""
    norm = re.sub(r"\s+", " ", m.group(0).strip().lower())
    norm = re.sub(r"\b(at\s+line\s+\d+|line\s+\d+|retry|still\s+failing)\b.*", "", norm).strip()
    return norm[:56]


@dataclass
class TaskSession:
    id: str
    topic: str
    process_name: str
    started_at: float
    updated_at: float
    last_rollup_at: float
    observation_count: int = 0
    rollup_count: int = 0
    snippets: list[str] = field(default_factory=list)
    windows: list[str] = field(default_factory=list)
    error_hits: dict[str, list[float]] = field(default_factory=dict)
    escalated_errors: list[str] = field(default_factory=list)
    last_memory_summary: str = ""

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "topic": self.topic,
            "process_name": self.process_name,
            "started_at": time.strftime("%H:%M:%S", time.localtime(self.started_at)),
            "updated_at": time.strftime("%H:%M:%S", time.localtime(self.updated_at)),
            "duration_min": round(max(0.0, (self.updated_at - self.started_at) / 60.0), 1),
            "observation_count": self.observation_count,
            "rollup_count": self.rollup_count,
            "windows": self.windows[:5],
            "recent_snippet": self.snippets[-1][:140] if self.snippets else "",
            "last_memory_summary": self.last_memory_summary,
            "active_errors": list(self.error_hits.keys())[:4],
        }


class TaskSessionTracker:
    """Thread-safe long-running task session tracker with periodic memory rollup & stuck detection."""

    def __init__(
        self,
        *,
        store_path: str | Path = "/opt/aura_x5/data/task_sessions.json",
        rollup_interval_s: float = 1200.0,  # 20 minutes
        min_obs_for_rollup: int = 3,
        stuck_window_s: float = 180.0,      # 3 minutes
        stuck_threshold: int = 3,
        session_gap_s: float = 1800.0,      # 30 min gap starts a new session
        on_rollup: Optional[Callable[[str, str, str], Optional[str]]] = None,
    ) -> None:
        self.store_path = Path(store_path)
        self.rollup_interval_s = float(rollup_interval_s)
        self.min_obs_for_rollup = int(min_obs_for_rollup)
        self.stuck_window_s = float(stuck_window_s)
        self.stuck_threshold = int(stuck_threshold)
        self.session_gap_s = float(session_gap_s)
        self.on_rollup = on_rollup
        self._lock = threading.RLock()
        self._sessions: list[TaskSession] = []
        self._load()

    def _load(self) -> None:
        if not self.store_path.is_file():
            return
        try:
            raw = json.loads(self.store_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                loaded: list[TaskSession] = []
                for item in raw[:20]:
                    if isinstance(item, dict) and item.get("id") and item.get("topic"):
                        loaded.append(
                            TaskSession(
                                **{k: v for k, v in item.items() if k in TaskSession.__dataclass_fields__}
                            )
                        )
                self._sessions = loaded
        except Exception:
            self._sessions = []

    def _save_locked(self) -> None:
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            data = json.dumps([asdict(s) for s in self._sessions[:20]], ensure_ascii=False).encode("utf-8")
            with tempfile.NamedTemporaryFile(dir=self.store_path.parent, delete=False) as out:
                tmp = Path(out.name)
                try:
                    out.write(data)
                    out.flush()
                    out.close()
                    tmp.replace(self.store_path)
                finally:
                    tmp.unlink(missing_ok=True)
        except OSError:
            pass

    def _find_or_create_locked(self, topic: str, process_name: str, now_ts: float) -> TaskSession:
        norm = topic.strip().lower()
        for sess in self._sessions:
            if sess.topic.strip().lower() == norm and (now_ts - sess.updated_at) <= self.session_gap_s:
                return sess
        sess = TaskSession(
            id=f"task-{int(now_ts)}-{uuid.uuid4().hex[:5]}",
            topic=topic,
            process_name=process_name,
            started_at=now_ts,
            updated_at=now_ts,
            last_rollup_at=now_ts,
        )
        self._sessions.insert(0, sess)
        self._sessions = self._sessions[:20]
        return sess

    def record(
        self,
        *,
        window_title: str,
        process_name: str = "",
        ocr_text: str = "",
        choice: str = "MEMORY_WORTHY",
        now_ts: Optional[float] = None,
    ) -> dict[str, Any]:
        """Record an observation into a long-running task session.

        Returns a dict containing:
          - `session`: public session summary
          - `rollup_memory`: optional distilled summary if periodic rollup fired
          - `stuck_escalation`: optional dict `{topic, error_signature, hits, prompt}` when stuck >= 3x
        """
        ts = float(now_ts if now_ts is not None else time.time())
        w_title = str(window_title or "").strip()[:120]
        p_name = str(process_name or "").strip()[:64]
        text = re.sub(r"\s+", " ", str(ocr_text or "").strip())[:500]
        topic = _extract_topic_key(w_title, p_name, text)

        rollup_payload: Optional[tuple[str, str, str]] = None
        stuck_escalation: Optional[dict[str, Any]] = None

        with self._lock:
            sess = self._find_or_create_locked(topic, p_name, ts)
            sess.updated_at = ts
            sess.observation_count += 1
            if w_title and w_title not in sess.windows:
                sess.windows.insert(0, w_title)
                sess.windows = sess.windows[:6]
            snippet = f"[{w_title or p_name}] {text[:180]}".strip()
            if snippet and (not sess.snippets or sess.snippets[-1] != snippet):
                sess.snippets.append(snippet)
                sess.snippets = sess.snippets[-10:]

            # Stuck-error detection: same error signature repeated >= N times within stuck_window_s
            err_sig = _extract_error_signature(f"{w_title} {text}") if choice == "TASK_OR_ERROR" else ""
            if err_sig:
                hits = [t for t in sess.error_hits.get(err_sig, []) if (ts - t) <= self.stuck_window_s]
                hits.append(ts)
                sess.error_hits[err_sig] = hits[-8:]
                if len(hits) >= self.stuck_threshold and err_sig not in sess.escalated_errors:
                    sess.escalated_errors.append(err_sig)
                    sess.escalated_errors = sess.escalated_errors[-8:]
                    ctx_block = "\n".join(sess.snippets[-4:])
                    stuck_escalation = {
                        "session_id": sess.id,
                        "topic": sess.topic,
                        "error_signature": err_sig,
                        "hits": len(hits),
                        "title": f"连续遇到报错 · {sess.topic[:12]}",
                        "summary": f"最近 3 分钟已连续遇到 {len(hits)} 次「{err_sig[:44]}」，要交给板端 DSH 后台分析根因与修复步骤吗？",
                        "prompt": (
                            f"用户在「{sess.topic}」任务中连续 {len(hits)} 次遇到同一报错：{err_sig}\n"
                            f"近期屏幕上下文：\n{ctx_block}\n"
                            "请直接给出：1) 最可能的根因 2) 2-3 条可立刻验证的排查/修复命令。"
                        ),
                    }

            # Periodic silent memory rollup (every rollup_interval_s with enough observations)
            if (
                sess.observation_count >= self.min_obs_for_rollup
                and (ts - sess.last_rollup_at) >= self.rollup_interval_s
            ):
                sess.last_rollup_at = ts
                sess.rollup_count += 1
                combined_body = "；".join(sess.snippets[-6:])[:1200]
                rollup_payload = (f"阶段工作复盘 · {sess.topic}", combined_body, "task_rollup")
            self._save_locked()
            sess_snap = sess.to_public_dict()
            sess_id = sess.id

        rollup_summary = ""
        if rollup_payload is not None and self.on_rollup is not None:
            try:
                rollup_summary = str(self.on_rollup(*rollup_payload) or "")
                if rollup_summary:
                    with self._lock:
                        for s in self._sessions:
                            if s.id == sess_id:
                                s.last_memory_summary = rollup_summary[:180]
                                self._save_locked()
                                sess_snap = s.to_public_dict()
                                break
            except Exception:
                pass

        return {
            "session": sess_snap,
            "rollup_memory": rollup_summary,
            "stuck_escalation": stuck_escalation,
        }

    def flush_due_rollups(self, now_ts: Optional[float] = None) -> list[dict[str, Any]]:
        """Periodic timer sweep: roll up any active session past rollup_interval_s."""
        ts = float(now_ts if now_ts is not None else time.time())
        due: list[tuple[str, str, str, str]] = []
        with self._lock:
            for sess in self._sessions:
                if (
                    sess.observation_count >= self.min_obs_for_rollup
                    and (ts - sess.last_rollup_at) >= self.rollup_interval_s
                    and (ts - sess.updated_at) <= self.session_gap_s
                    and sess.snippets
                ):
                    sess.last_rollup_at = ts
                    sess.rollup_count += 1
                    body = "；".join(sess.snippets[-6:])[:1200]
                    due.append((sess.id, f"定时工作复盘 · {sess.topic}", body, "task_rollup"))
            if due:
                self._save_locked()

        results: list[dict[str, Any]] = []
        for sid, title, body, src in due:
            summary = ""
            if self.on_rollup is not None:
                try:
                    summary = str(self.on_rollup(title, body, src) or "")
                except Exception:
                    summary = ""
            if summary:
                with self._lock:
                    for s in self._sessions:
                        if s.id == sid:
                            s.last_memory_summary = summary[:180]
                            self._save_locked()
                            break
            results.append({"session_id": sid, "title": title, "summary": summary})
        return results

    def list_sessions(self, limit: int = 8) -> list[dict[str, Any]]:
        with self._lock:
            return [s.to_public_dict() for s in self._sessions[: max(1, min(limit, 20))]]

    def build_dsh_context(self, max_chars: int = 600, now_ts: Optional[float] = None) -> str:
        """Return compact recent 30-minute work session context to enrich board DSH prompts."""
        ts = float(now_ts if now_ts is not None else time.time())
        lines: list[str] = []
        with self._lock:
            for sess in self._sessions[:3]:
                if (ts - sess.updated_at) > self.session_gap_s:
                    continue
                tail = sess.snippets[-1][:140] if sess.snippets else ""
                lines.append(f"- 正在进行「{sess.topic}」(记录{sess.observation_count}次): {tail}")
        return "\n".join(lines)[:max_chars]

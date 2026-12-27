"""Minimal Blackbox Trajectory Recorder for AURA-X5 (JSONL, linked by trace_id).

Every brain wakeup records a complete, auditable trajectory:
  {
    "trace_id": str,
    "timestamp": str,
    "context_snapshot": dict,
    "brain_decision": dict | None,
    "tool_calls": list[dict],
    "user_feedback": dict | None
  }

Append-only JSONL persistence ensures crash safety: each mutation appends the
latest complete snapshot for that `trace_id`, so both direct JSONL inspection
and `get_trace(trace_id)` always see the full closed-loop record.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import threading
import uuid
from typing import Any, Callable, Optional

CST = timezone(timedelta(hours=8))

FEEDBACK_NORMALIZATION: dict[str, str] = {
    "approve": "accept",
    "accept": "accept",
    "snooze": "snooze",
    "defer": "snooze",
    "reject": "dismiss",
    "dismiss": "dismiss",
    "ignore": "dismiss",
}

ALLOWED_FEEDBACK_VALUES = ("accept", "snooze", "dismiss")


def _local_tz():
    raw_offset = os.environ.get("AURA_TZ_OFFSET_MINUTES", "").strip()
    if raw_offset:
        try:
            minutes = int(raw_offset)
            if -720 <= minutes <= 840:
                return timezone(timedelta(minutes=minutes))
        except ValueError:
            pass
    return datetime.now().astimezone().tzinfo or CST


def _now_iso() -> str:
    return datetime.now(_local_tz()).isoformat(timespec="milliseconds")


def new_trace_id(prefix: str = "tr") -> str:
    return f"{prefix}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}"


class BlackboxTraceLogger:
    """Thread-safe local JSONL trajectory recorder keyed by unique trace_id."""

    def __init__(
        self,
        log_path: str | Path = "/opt/aura_x5/data/blackbox_traces.jsonl",
        *,
        clock_iso: Optional[Callable[[], str]] = None,
        max_cached_traces: int = 512,
    ) -> None:
        self.log_path = Path(log_path)
        self._clock_iso = clock_iso or _now_iso
        self._max_cached = max(32, int(max_cached_traces))
        self._lock = threading.RLock()
        self._traces: dict[str, dict[str, Any]] = {}
        self._trace_order: list[str] = []
        self._proposal_to_trace: dict[str, str] = {}
        self._load_existing()

    def _load_existing(self) -> None:
        if not self.log_path.is_file():
            return
        try:
            with self.log_path.open("r", encoding="utf-8") as fh:
                for raw_line in fh:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(item, dict):
                        continue
                    tid = str(item.get("trace_id") or "").strip()
                    if not tid:
                        continue
                    record = self._normalize_record(item)
                    self._put_cache_locked(record)
                    self._index_proposal_locked(record)
        except OSError:
            return

    @staticmethod
    def _normalize_record(raw: dict[str, Any]) -> dict[str, Any]:
        return {
            "trace_id": str(raw["trace_id"]),
            "timestamp": str(raw.get("timestamp") or _now_iso()),
            "context_snapshot": dict(raw.get("context_snapshot") or {}),
            "brain_decision": (
                dict(raw["brain_decision"])
                if isinstance(raw.get("brain_decision"), dict)
                else None
            ),
            "tool_calls": list(raw.get("tool_calls") or []),
            "user_feedback": (
                dict(raw["user_feedback"])
                if isinstance(raw.get("user_feedback"), dict)
                else None
            ),
        }

    def _put_cache_locked(self, record: dict[str, Any]) -> None:
        tid = record["trace_id"]
        if tid not in self._traces:
            self._trace_order.append(tid)
        self._traces[tid] = record
        while len(self._trace_order) > self._max_cached:
            oldest = self._trace_order.pop(0)
            self._traces.pop(oldest, None)

    def _index_proposal_locked(self, record: dict[str, Any]) -> None:
        decision = record.get("brain_decision")
        if isinstance(decision, dict):
            pid = str(decision.get("proposal_id") or "").strip()
            if pid:
                self._proposal_to_trace[pid] = record["trace_id"]
        for call in record.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            res = call.get("result")
            if isinstance(res, dict):
                pid = str(res.get("proposal_id") or "").strip()
                if pid:
                    self._proposal_to_trace[pid] = record["trace_id"]

    def _append_jsonl_locked(self, record: dict[str, Any]) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())

    @staticmethod
    def _clone(record: dict[str, Any]) -> dict[str, Any]:
        return json.loads(json.dumps(record, ensure_ascii=False))

    def _ensure_trace_locked(
        self,
        trace_id: Optional[str] = None,
        *,
        context_snapshot: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        tid = str(trace_id or "").strip() or new_trace_id()
        existing = self._traces.get(tid)
        if existing is not None:
            if context_snapshot is not None:
                existing["context_snapshot"] = dict(context_snapshot)
            return existing
        record: dict[str, Any] = {
            "trace_id": tid,
            "timestamp": self._clock_iso(),
            "context_snapshot": dict(context_snapshot or {}),
            "brain_decision": None,
            "tool_calls": [],
            "user_feedback": None,
        }
        self._put_cache_locked(record)
        return record

    def start_trace(
        self,
        *,
        trace_id: Optional[str] = None,
        context_snapshot: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Start or refresh a wakeup trace with its objective context snapshot."""
        with self._lock:
            record = self._ensure_trace_locked(trace_id, context_snapshot=context_snapshot)
            self._append_jsonl_locked(record)
            return self._clone(record)

    def record_tool_call(
        self,
        trace_id: str,
        *,
        tool: str,
        arguments: dict[str, Any],
        result: dict[str, Any],
        duration_ms: float = 0.0,
    ) -> dict[str, Any]:
        """Record an atomic tool invocation on the trace and persist to JSONL."""
        if not str(trace_id or "").strip():
            raise ValueError("trace_id is required")
        with self._lock:
            record = self._ensure_trace_locked(trace_id)
            record["tool_calls"].append({
                "tool": str(tool),
                "arguments": dict(arguments),
                "result": dict(result),
                "ok": bool(result.get("ok", False)),
                "duration_ms": round(float(duration_ms), 2),
                "timestamp": self._clock_iso(),
            })
            self._index_proposal_locked(record)
            self._append_jsonl_locked(record)
            return self._clone(record)

    def record_decision(
        self,
        trace_id: str,
        decision: dict[str, Any],
        *,
        proposal_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Record the finite-protocol brain decision (`SILENT` / `TIMELINE_NOTE` / `ACTION_CARD`)."""
        if not str(trace_id or "").strip():
            raise ValueError("trace_id is required")
        if not isinstance(decision, dict):
            raise ValueError("decision must be a dict")
        with self._lock:
            record = self._ensure_trace_locked(trace_id)
            stored = dict(decision)
            if proposal_id:
                stored["proposal_id"] = str(proposal_id)
                self._proposal_to_trace[str(proposal_id)] = record["trace_id"]
            record["brain_decision"] = stored
            self._index_proposal_locked(record)
            self._append_jsonl_locked(record)
            return self._clone(record)

    def bind_proposal(self, proposal_id: str, trace_id: str) -> None:
        pid = str(proposal_id or "").strip()
        tid = str(trace_id or "").strip()
        if not pid or not tid:
            raise ValueError("proposal_id and trace_id are required")
        with self._lock:
            self._proposal_to_trace[pid] = tid

    def resolve_trace_id_for_proposal(self, proposal_id: str) -> Optional[str]:
        pid = str(proposal_id or "").strip()
        if not pid:
            return None
        with self._lock:
            return self._proposal_to_trace.get(pid)

    def record_user_feedback(
        self,
        *,
        decision: str,
        trace_id: Optional[str] = None,
        proposal_id: Optional[str] = None,
        actor: str = "touch_7inch",
        button_id: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Attach 7-inch touch/gesture/PC user feedback back to the originating trace_id."""
        raw_dec = str(decision or "").strip().lower()
        normalized = FEEDBACK_NORMALIZATION.get(raw_dec)
        if normalized not in ALLOWED_FEEDBACK_VALUES:
            raise ValueError(f"unsupported user feedback decision: {decision}")

        with self._lock:
            tid = str(trace_id or "").strip()
            pid = str(proposal_id or "").strip()
            if not tid and pid:
                tid = self._proposal_to_trace.get(pid, "")
            if not tid:
                return None
            record = self._ensure_trace_locked(tid)
            feedback: dict[str, Any] = {
                "feedback": normalized,
                "raw_decision": raw_dec,
                "actor": str(actor or "touch_7inch"),
                "timestamp": self._clock_iso(),
            }
            if pid:
                feedback["proposal_id"] = pid
            if button_id:
                feedback["button_id"] = str(button_id)
            record["user_feedback"] = feedback
            self._append_jsonl_locked(record)
            return self._clone(record)

    def get_trace(self, trace_id: str) -> Optional[dict[str, Any]]:
        tid = str(trace_id or "").strip()
        if not tid:
            return None
        with self._lock:
            rec = self._traces.get(tid)
            return self._clone(rec) if rec is not None else None

    def list_traces(self, limit: int = 50) -> list[dict[str, Any]]:
        cap = max(1, min(200, int(limit)))
        with self._lock:
            tids = list(reversed(self._trace_order[-cap:]))
            return [self._clone(self._traces[tid]) for tid in tids if tid in self._traces]

"""Cross-process aware event bus shared by voice, gesture, character and UI layers.

Every subsystem publishes plain dict events:
  1. In-process subscribers receive them synchronously.
  2. A JSONL mirror is appended to `/var/log/aura_events.jsonl` under an advisory file lock
     so multiple systemd daemons never interleave lines.
  3. Events are asynchronously forwarded to the device Hub (`hdmi_server` on 127.0.0.1:18080)
     so voice, gesture, character state, servo and 7" touch UI react in real time.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows host unit tests
    fcntl = None  # type: ignore

Handler = Callable[[str, Dict[str, Any]], None]

DEFAULT_HUB_EVENT_URL = os.environ.get("AURA_HUB_EVENT_URL", "http://127.0.0.1:18080/api/event")


class EventBus:
    """Thread-safe topic pub/sub with wildcard subscriptions, safe JSONL log, and Hub bridge."""

    def __init__(
        self,
        log_path: str | None = "/var/log/aura_events.jsonl",
        hub_url: str | None = DEFAULT_HUB_EVENT_URL,
    ):
        self._lock = threading.RLock()
        self._subs: List[tuple[str, Handler]] = []
        self._log_path = log_path
        self._hub_url = (hub_url or "").strip() or None
        self._seq = 0
        self._pid = os.getpid()
        self._tx_queue: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=256)
        self._tx_started = False

        if log_path:
            try:
                os.makedirs(os.path.dirname(log_path), exist_ok=True)
            except OSError:
                self._log_path = None

    def _ensure_forwarder(self) -> None:
        if not self._hub_url or self._tx_started:
            return
        with self._lock:
            if self._tx_started:
                return
            self._tx_started = True
            t = threading.Thread(target=self._forward_loop, name="bus-hub-forward", daemon=True)
            t.start()

    def _forward_loop(self) -> None:
        while True:
            event = self._tx_queue.get()
            if not self._hub_url:
                continue
            try:
                body = json.dumps(event, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(
                    self._hub_url,
                    data=body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=1.2) as resp:
                    resp.read(64)
            except Exception:
                # Hub may be restarting; never block or crash the producer daemon.
                pass

    def subscribe(self, topic: str, handler: Handler) -> None:
        """Subscribe to an exact topic, or to a prefix when topic ends with '*'."""
        with self._lock:
            self._subs.append((topic, handler))

    def unsubscribe(self, handler: Handler) -> None:
        with self._lock:
            self._subs = [(t, h) for t, h in self._subs if h is not handler]

    def publish(
        self,
        topic: str,
        payload: Dict[str, Any] | None = None,
        *,
        persist: bool = True,
        forward: bool = True,
    ) -> Dict[str, Any]:
        data = dict(payload or {})
        with self._lock:
            self._seq += 1
            event = {
                "seq": self._seq,
                "pid": self._pid,
                "ts": round(time.time(), 3),
                "topic": topic,
                **data,
            }
            subs = list(self._subs)

        for pattern, handler in subs:
            if pattern.endswith("*"):
                if not topic.startswith(pattern[:-1]):
                    continue
            elif pattern != topic:
                continue
            try:
                handler(topic, event)
            except Exception as exc:  # a broken subscriber must never stall the producer
                print(f"[bus] subscriber error on {topic}: {type(exc).__name__}: {exc}", flush=True)

        if persist and self._log_path:
            try:
                line = json.dumps(event, ensure_ascii=False) + "\n"
                with open(self._log_path, "a", encoding="utf-8") as fh:
                    if fcntl is not None:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                    try:
                        fh.write(line)
                        fh.flush()
                    finally:
                        if fcntl is not None:
                            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass

        if forward and self._hub_url:
            self._ensure_forwarder()
            try:
                self._tx_queue.put_nowait(event)
            except queue.Full:
                try:
                    self._tx_queue.get_nowait()
                    self._tx_queue.put_nowait(event)
                except queue.Empty:
                    pass

        return event

    def recent(self, limit: int = 50) -> List[Dict[str, Any]]:
        if not self._log_path or not os.path.exists(self._log_path):
            return []
        try:
            with open(self._log_path, "r", encoding="utf-8") as fh:
                lines = fh.readlines()[-limit:]
            return [json.loads(line) for line in lines if line.strip()]
        except (OSError, json.JSONDecodeError):
            return []


BUS = EventBus()

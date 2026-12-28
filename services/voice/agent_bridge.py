"""Thin voice-to-central-orchestrator bridge for AURA-X5.

All legacy hardcoded keyword intent tables, inline `[ACT:...]` tag hacks, duplicate LLM
backends (`LocalQwenBackend`, `DeepSeekBackend`, `RuleBackend`, `VisionBackend`), and
hidden fallback routers have been removed. Every utterance goes directly through the
single central resident `dsh` brain (via `POST /api/agent/chat` -> loopback `/wake`) so prompts, recalled
memories, native tool calls, delegations, and failures are 100% white-box visible.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import datetime
import json
import os
import re
import threading
import time
from typing import Any, Dict, Iterator, List, Optional
import urllib.request

HUB_BASE_URL = os.environ.get("AURA_HUB_BASE_URL", "http://127.0.0.1:18080")
SENTENCE_SPLIT_RE = re.compile(r"([。！？!?;；\n]+)")


def split_complete_sentences(buffer: str, min_chars: int = 8) -> tuple[List[str], str]:
    """Pop complete sentences from a text buffer, keeping any trailing fragment."""
    parts = SENTENCE_SPLIT_RE.split(buffer)
    sentences: List[str] = []
    acc = ""
    i = 0
    while i + 1 < len(parts):
        seg = (acc + parts[i] + parts[i + 1]).strip()
        acc = ""
        if len(seg) >= min_chars:
            sentences.append(seg)
        else:
            acc = seg
        i += 2
    remainder = (acc + parts[-1]) if parts else buffer
    return sentences, remainder


@dataclass
class AgentReply:
    text: str
    backend: str
    route: str = ""
    latency_s: float = 0.0
    first_token_s: float = 0.0
    emotion: str = "NORMAL"
    actions: List[Dict[str, Any]] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "backend": self.backend,
            "route": self.route,
            "latency_s": round(self.latency_s, 2),
            "first_token_s": round(self.first_token_s, 2),
            "emotion": self.emotion,
            "actions": self.actions,
            **self.meta,
        }


class HubContextClient:
    """HTTP client talking to the local board hub (`hdmi_server.py` :18080)."""

    def __init__(self, base_url: str = HUB_BASE_URL):
        self.base_url = base_url.rstrip("/")

    def _get_json(self, path: str, timeout: float = 1.5) -> Dict[str, Any]:
        req = urllib.request.Request(f"{self.base_url}{path}", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _post_json(self, path: str, payload: Dict[str, Any], timeout: float = 2.0) -> Dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def get_calendar(self) -> Optional[Dict[str, Any]]:
        try:
            data = self._get_json("/api/timeline", timeout=1.2)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not isinstance(data.get("events"), list):
            return None
        if not all(
            isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("date", "start_time", "title"))
            for e in data["events"]
        ):
            return None
        return data

    def get_follow_status(self) -> Dict[str, Any]:
        try:
            data = self._get_json("/api/follow/status", timeout=1.0)
            return data.get("state", {}) if isinstance(data, dict) else {}
        except Exception:
            return {}


def format_calendar_reply(calendar: Optional[Dict[str, Any]]) -> tuple[str, List[Dict[str, Any]]]:
    """Deterministic formatter for synced board calendar status (offline/stale/private/empty)."""
    actions: List[Dict[str, Any]] = [{"type": "switch_room", "room": "calendar"}]
    if calendar is None:
        return "暂时无法读取日历，请稍后再试。", actions
    if calendar.get("private"):
        return "隐私模式已开启，日程内容已隐藏。", []
    if not calendar.get("configured"):
        return "日历还没有配对，请先连接桌面端。", actions
    if not calendar.get("last_synced"):
        return "还没有收到桌面端的日程，请等待首次同步。", actions

    today = datetime.date.today().isoformat()
    todays = sorted(
        (e for e in calendar["events"] if e["date"] == today),
        key=lambda event: event["start_time"],
    )
    if calendar.get("online"):
        prefix = ""
    elif calendar.get("stale"):
        prefix = "日历离线且缓存已过期，请重新连接电脑核对。以下是旧缓存记录。"
    else:
        prefix = "日历离线，以下是上次同步的记录。"
    if todays:
        items = "、".join(f"{e['start_time']}{e['title']}" for e in todays[:3])
        return f"{prefix}今天有{len(todays)}项安排，{items}。", actions
    return prefix + "今天日历上暂时没有安排。", actions


class AgentRouter:
    """Single-brain voice facade forwarding every utterance to `/api/agent/chat`."""

    def __init__(self, system_prompt: str = "", prefer: str = "auto", hub_url: str = HUB_BASE_URL):
        self.system_prompt = system_prompt
        self.prefer = prefer
        self.hub = HubContextClient(hub_url)
        self._lock = threading.Lock()
        self.history: List[Dict[str, str]] = []

    def close(self) -> None:
        return None

    def _record_turn(self, user_text: str, reply_text: str) -> None:
        with self._lock:
            self.history.append({"role": "user", "content": user_text})
            self.history.append({"role": "assistant", "content": reply_text})
            if len(self.history) > 12:
                self.history = self.history[-12:]

    def _try_tool_intent(self, user_text: str) -> Optional[AgentReply]:
        """Calendar status formatter retained only for unit verification; live voice uses `/api/agent/chat`."""
        t = (user_text or "").strip()
        if any(k in t for k in ("日历", "日程", "安排", "待办", "提醒", "会议")):
            t0 = time.monotonic()
            reply, actions = format_calendar_reply(self.hub.get_calendar())
            return AgentReply(
                text=reply,
                backend="skill.calendar",
                route="skill/calendar",
                latency_s=time.monotonic() - t0,
                emotion="HAPPY",
                actions=actions,
            )
        return None

    def ask_stream(self, user_text: str, timeout: float = 85.0) -> Iterator[Dict[str, Any]]:
        """Send utterance directly to the board-resident dsh brain via /api/agent/chat (zero silent fallback)."""
        t0 = time.monotonic()
        try:
            res = self.hub._post_json(
                "/api/agent/chat",
                {"text": user_text, "source": "voice", "wait": True},
                timeout=timeout,
            )
            turn = res.get("turn") if isinstance(res.get("turn"), dict) else {}
            ok = bool(turn.get("ok") if turn else res.get("ok"))
            reply_text = str(turn.get("final_reply") or res.get("reply") or "").strip()
            err_text = str(turn.get("error") or res.get("error") or "").strip()
            if not ok or not reply_text:
                msg = f"模型调用未返回有效回复：{err_text or 'empty reply'}"
                reply = AgentReply(
                    text=msg,
                    backend=str(turn.get("model_tier") or "orchestrator_error"),
                    route="central_orchestrator/error",
                    latency_s=time.monotonic() - t0,
                    meta={"turn_id": turn.get("id"), "error": err_text, "tool_calls": turn.get("tool_calls") or []},
                )
                yield {"event": "sentence", "text": reply.text}
                yield {"event": "done", "reply": reply}
                return

            reply = AgentReply(
                text=reply_text,
                backend=str(turn.get("model_name") or turn.get("model_tier") or "orchestrator"),
                route=f"central_orchestrator/{turn.get('model_tier', 'local_qwen')}",
                latency_s=time.monotonic() - t0,
                actions=list(turn.get("tool_calls") or []),
                meta={"turn_id": turn.get("id"), "model_tier": turn.get("model_tier")},
            )
            self._record_turn(user_text, reply.text)
            sents, rem = split_complete_sentences(reply.text, min_chars=6)
            for s in sents:
                yield {"event": "sentence", "text": s}
            if rem.strip():
                yield {"event": "sentence", "text": rem.strip()}
            yield {"event": "done", "reply": reply}
            return
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            reply = AgentReply(
                text=f"中心智能体接口不可达：{err[:60]}",
                backend="orchestrator_unreachable",
                route="central_orchestrator/unreachable",
                latency_s=time.monotonic() - t0,
                meta={"error": err},
            )
            yield {"event": "sentence", "text": reply.text}
            yield {"event": "done", "reply": reply}
            return

    def ask(self, user_text: str, timeout: float = 85.0) -> AgentReply:
        final_reply: Optional[AgentReply] = None
        for item in self.ask_stream(user_text, timeout=timeout):
            if item.get("event") == "done":
                final_reply = item["reply"]
        if final_reply is None:
            raise RuntimeError("agent stream produced no final reply")
        return final_reply

    def status(self) -> Dict[str, Any]:
        try:
            data = self.hub._get_json("/api/agent/models", timeout=1.2)
            models = data.get("models") or {}
            return {
                "central_orchestrator": True,
                "primary_chat_model": models.get("primary_chat_model", "local_qwen"),
                "cloud_configured": bool((models.get("cloud_llm") or {}).get("api_key_configured")),
            }
        except Exception:
            return {"central_orchestrator": False}

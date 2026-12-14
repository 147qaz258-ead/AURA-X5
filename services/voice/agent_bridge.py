"""Unified, model-agnostic agent interface for the AURA-X5 desktop companion.

Design principles:
  * Core pipeline never hard-codes a single LLM framework; requests flow through `AgentRouter`.
  * Supports multi-turn conversation history, live device/PC context injection (calendar,
    memory journal, active window, taskboard), and structured tool actions that control the
    device (switch UI room, volume, servo, memory capture, DSH task dispatch, proposal approval).
  * Streams replies sentence-by-sentence via `ask_stream()` so TTS can synthesize and speak
    the first sentence while the model is still generating.
"""
from __future__ import annotations

import base64
import datetime
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

WHALE_DIR = "/opt/whale01"
AURA_FIRMWARE = "/opt/aura_x5/firmware"
WORKER = str(Path(__file__).with_name("qwen_worker.py"))
HUB_BASE_URL = os.environ.get("AURA_HUB_BASE_URL", "http://127.0.0.1:18080")
DEFAULT_ENV_FILES = (
    os.environ.get("AURA_ENV_FILE", ""),
    "/etc/whale01.env",
    "/etc/aura.env",
)


def _load_secret(name: str, default: str = "") -> str:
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


ACTION_TAG_RE = re.compile(r"\[ACT:([a-zA-Z0-9_=-]+)\]")


def extract_action_tags(text: str) -> tuple[str, List[Dict[str, Any]]]:
    """Parse and strip optional inline [ACT:...] tags emitted by the LLM."""
    actions: List[Dict[str, Any]] = []
    for raw in ACTION_TAG_RE.findall(text or ""):
        if "=" in raw:
            k, v = raw.split("=", 1)
            k, v = k.strip().lower(), v.strip().lower()
            if k == "room" and v in ("now", "calendar", "inbox", "memory", "hw"):
                actions.append({"type": "switch_room", "room": v})
            elif k == "servo":
                actions.append({"type": "servo", "action": v})
            elif k == "follow":
                actions.append({"type": "face_follow", "enabled": v in ("on", "true", "1", "start")})
            elif k == "state":
                actions.append({"type": "set_character_state", "state": v.upper()})
        elif raw.strip().lower() == "desktop":
            actions.append({"type": "open_desktop"})
    clean = ACTION_TAG_RE.sub("", text or "").strip()
    clean = re.sub(r"\s{2,}", " ", clean)
    return clean, actions

for extra in (WHALE_DIR, AURA_FIRMWARE):
    if extra not in sys.path and os.path.isdir(extra):
        sys.path.insert(0, extra)

SENTENCE_SPLIT_RE = re.compile(r"([。！？!?;；\n]+)")


def split_complete_sentences(buffer: str, min_chars: int = 8) -> tuple[List[str], str]:
    """Pop complete sentences from a streaming delta buffer, keeping trailing fragment."""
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
    """Fetches real-time desktop context, calendar, memories, and executes hub actions."""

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

    def get_snapshot(self) -> Dict[str, Any]:
        try:
            data = self._get_json("/api/status", timeout=1.2)
            return data.get("state", {}) if isinstance(data, dict) else {}
        except Exception:
            return {}

    def get_calendar(self) -> Optional[Dict[str, Any]]:
        try:
            data = self._get_json("/api/timeline", timeout=1.2)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not isinstance(data.get("events"), list):
            return None
        if not all(isinstance(e, dict) and all(isinstance(e.get(k), str)
                   for k in ("date", "start_time", "title")) for e in data["events"]):
            return None
        return data

    def get_follow_status(self) -> Dict[str, Any]:
        try:
            data = self._get_json("/api/follow/status", timeout=1.0)
            return data.get("state", {}) if isinstance(data, dict) else {}
        except Exception:
            return {}

    def get_camera_snapshot(self, timeout: float = 2.5) -> bytes:
        try:
            req = urllib.request.Request(f"{self.base_url}/follow/snapshot.jpg", method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception:
            return b""

    def execute_action(self, action: Dict[str, Any]) -> bool:
        try:
            self._post_json("/api/agent/action", action, timeout=2.0)
            return True
        except Exception:
            return False


class VisionBackend:
    """On-demand multimodal vision using Zhipu GLM-4V-Flash over the live YB-MEV04 frame."""

    def __init__(self, api_key: str | None = None, model: str | None = None):
        self.api_key = (api_key or _load_secret("ZHIPU_API_KEY")).strip()
        self.base_url = os.environ.get(
            "ZHIPU_BASE_URL", "https://open.bigmodel.cn/api/paas/v4/chat/completions"
        ).strip()
        self.model = (model or os.environ.get("ZHIPU_VISION_MODEL", "glm-4v-flash")).strip()

    def available(self) -> bool:
        return bool(self.api_key)

    def describe(self, jpeg: bytes, question: str, timeout: float = 12.0) -> str:
        if not self.api_key or not jpeg:
            raise RuntimeError("vision backend or camera frame unavailable")
        b64 = base64.b64encode(jpeg).decode("ascii")
        prompt = (
            "你是住在用户桌上的可爱桌面机器人小星，现在正通过你自己的前置摄像头看着眼前画面。"
            "请直接用自然口语中文回答用户的问题，1到2句话，不超过55字，不要说'图片中'或用Markdown。"
            f"用户问：{question}"
        )
        body = json.dumps(
            {
                "model": self.model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                            {"type": "text", "text": prompt},
                        ],
                    }
                ],
                "max_tokens": 120,
                "temperature": 0.4,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            self.base_url,
            data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return (data["choices"][0]["message"]["content"] or "").strip()


class AgentBackend:
    name = "base"

    def available(self) -> bool:  # pragma: no cover
        return False

    def ask(
        self,
        user_text: str,
        system_prompt: str = "",
        history: Optional[List[Dict[str, str]]] = None,
        timeout: float = 30.0,
    ) -> AgentReply:  # pragma: no cover
        raise NotImplementedError

    def ask_stream(
        self,
        user_text: str,
        system_prompt: str = "",
        history: Optional[List[Dict[str, str]]] = None,
        timeout: float = 30.0,
    ) -> Iterator[Dict[str, Any]]:
        reply = self.ask(user_text, system_prompt=system_prompt, history=history, timeout=timeout)
        yield {"event": "chunk", "delta": reply.text}
        yield {"event": "done", "reply": reply}


def _ros_env() -> Dict[str, str]:
    env = dict(os.environ)
    lib_dirs = [
        "/opt/tros/humble/lib/aarch64-linux-gnu",
        "/opt/tros/humble/lib",
        "/opt/ros/humble/lib/aarch64-linux-gnu",
        "/opt/ros/humble/lib",
    ]
    env["LD_LIBRARY_PATH"] = ":".join(lib_dirs + [env.get("LD_LIBRARY_PATH", "")])
    py_dirs = [
        "/opt/tros/humble/lib/python3.10/site-packages",
        "/opt/tros/humble/local/lib/python3.10/dist-packages",
        "/opt/ros/humble/lib/python3.10/site-packages",
        "/opt/ros/humble/local/lib/python3.10/dist-packages",
    ]
    env["PYTHONPATH"] = ":".join(py_dirs + [env.get("PYTHONPATH", "")])
    env.setdefault("AMENT_PREFIX_PATH", "/opt/tros/humble:/opt/ros/humble")
    env.setdefault("HOME", "/root")
    env.setdefault("ROS_HOME", "/tmp/aura_ros")
    env.setdefault("ROS_LOG_DIR", "/tmp/aura_ros/log")
    try:
        os.makedirs(env["ROS_LOG_DIR"], exist_ok=True)
    except OSError:
        pass
    return env


class LocalQwenBackend(AgentBackend):
    """Resident streaming bridge to on-board Qwen2.5-1.5B (`hobot_llamacpp`)."""

    name = "local_qwen"

    def __init__(self, worker: str = WORKER, timeout: float = 45.0):
        self.worker = worker
        self.timeout = timeout
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._req_seq = 0

    def available(self) -> bool:
        if not os.path.exists(self.worker):
            return False
        if not os.path.exists("/opt/ros/humble/lib/librcl_action.so"):
            return False
        return subprocess.run(["pgrep", "-f", "hobot_llamacpp"], capture_output=True).returncode == 0

    def _ensure_daemon(self) -> subprocess.Popen:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        self._kill_daemon()
        proc = subprocess.Popen(
            [sys.executable, self.worker, "--daemon"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=_ros_env(),
        )
        assert proc.stdout is not None
        t0 = time.monotonic()
        while time.monotonic() - t0 < 15.0:
            line = proc.stdout.readline()
            if not line:
                err = (proc.stderr.read() if proc.stderr else "")[-300:]
                raise RuntimeError(f"qwen daemon exited early: {err}")
            msg = json.loads(line)
            if msg.get("event") == "ready":
                self._proc = proc
                return proc
            if msg.get("event") == "error":
                raise RuntimeError(msg.get("error", "qwen daemon init failed"))
        proc.kill()
        raise RuntimeError("qwen daemon did not become ready in time")

    def _kill_daemon(self) -> None:
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None

    def close(self) -> None:
        with self._lock:
            self._kill_daemon()

    @staticmethod
    def _compose_prompt(user_text: str, history: Optional[List[Dict[str, str]]], context_hint: str = "") -> str:
        """Keep prompt clean single-line for `hobot_llamacpp` so prefill stays fast (~2s)."""
        clean = " ".join((user_text or "").splitlines()).strip()
        if history:
            last_user = next((h.get("content", "") for h in reversed(history) if h.get("role") == "user"), "")
            if last_user and len(clean) <= 10 and any(k in clean for k in ("呢", "吗", "那", "然后", "还有", "为什么")):
                return f"接上句“{last_user[:16]}”，{clean}"
        return clean

    def ask_stream(
        self,
        user_text: str,
        system_prompt: str = "",
        history: Optional[List[Dict[str, str]]] = None,
        timeout: float = 35.0,
        context_hint: str = "",
    ) -> Iterator[Dict[str, Any]]:
        prompt = self._compose_prompt(user_text, history, context_hint=context_hint)
        with self._lock:
            proc = self._ensure_daemon()
            assert proc.stdin is not None and proc.stdout is not None
            self._req_seq += 1
            req_id = f"q-{self._req_seq}"
            t0 = time.monotonic()
            try:
                proc.stdin.write(json.dumps({"id": req_id, "prompt": prompt}, ensure_ascii=False) + "\n")
                proc.stdin.flush()
            except BrokenPipeError:
                self._kill_daemon()
                proc = self._ensure_daemon()
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(json.dumps({"id": req_id, "prompt": prompt}, ensure_ascii=False) + "\n")
                proc.stdin.flush()

            while True:
                line = proc.stdout.readline()
                if not line:
                    self._kill_daemon()
                    raise RuntimeError("qwen daemon pipe closed mid-turn")
                msg = json.loads(line)
                if msg.get("id") and msg.get("id") != req_id:
                    continue
                ev = msg.get("event")
                if ev == "chunk":
                    yield {"event": "chunk", "delta": msg.get("delta", "")}
                elif ev == "done":
                    if not msg.get("ok"):
                        raise RuntimeError(msg.get("error", "qwen turn failed"))
                    reply = AgentReply(
                        text=msg["text"],
                        backend=self.name,
                        latency_s=time.monotonic() - t0,
                        first_token_s=float(msg.get("first_token_s", 0.0)),
                        meta={"chunks": msg.get("chunks", 0)},
                    )
                    yield {"event": "done", "reply": reply}
                    return
                elif ev == "error":
                    self._kill_daemon()
                    raise RuntimeError(msg.get("error", "qwen daemon error"))

    def ask(
        self,
        user_text: str,
        system_prompt: str = "",
        history: Optional[List[Dict[str, str]]] = None,
        timeout: float = 35.0,
    ) -> AgentReply:
        final_reply: Optional[AgentReply] = None
        for item in self.ask_stream(user_text, system_prompt=system_prompt, history=history, timeout=timeout):
            if item.get("event") == "done":
                final_reply = item["reply"]
        if final_reply is None:
            raise RuntimeError("qwen daemon finished without reply")
        return final_reply


class DeepSeekBackend(AgentBackend):
    """Low-latency streaming OpenAI-compatible chat backend (DeepSeek)."""

    name = "deepseek"

    def __init__(self, api_key: str | None = None, base_url: str | None = None, model: str | None = None):
        self.api_key = (api_key or _load_secret("DEEPSEEK_API_KEY")).strip()
        self.base_url = (base_url or _load_secret("DEEPSEEK_BASE_URL", "https://api.deepseek.com/chat/completions")).strip()
        self.model = (model or _load_secret("DEEPSEEK_MODEL", "deepseek-chat")).strip()

    def available(self) -> bool:
        return bool(self.api_key)

    def _build_messages(
        self,
        user_text: str,
        system_prompt: str = "",
        history: Optional[List[Dict[str, str]]] = None,
    ) -> List[Dict[str, str]]:
        messages: List[Dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        if history:
            messages.extend(history[-10:])
        messages.append({"role": "user", "content": user_text})
        return messages

    def ask(
        self,
        user_text: str,
        system_prompt: str = "",
        history: Optional[List[Dict[str, str]]] = None,
        timeout: float = 20.0,
    ) -> AgentReply:
        messages = self._build_messages(user_text, system_prompt, history)
        body = json.dumps({"model": self.model, "messages": messages, "temperature": 0.65, "max_tokens": 180}).encode()
        req = urllib.request.Request(
            self.base_url,
            data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        t0 = time.monotonic()
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = (data["choices"][0]["message"]["content"] or "").strip()
        return AgentReply(text=text, backend=self.name, latency_s=time.monotonic() - t0)

    def ask_stream(
        self,
        user_text: str,
        system_prompt: str = "",
        history: Optional[List[Dict[str, str]]] = None,
        timeout: float = 20.0,
    ) -> Iterator[Dict[str, Any]]:
        messages = self._build_messages(user_text, system_prompt, history)
        body = json.dumps(
            {
                "model": self.model,
                "messages": messages,
                "temperature": 0.65,
                "max_tokens": 180,
                "stream": True,
            }
        ).encode()
        req = urllib.request.Request(
            self.base_url,
            data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        t0 = time.monotonic()
        first_token_s = 0.0
        full: List[str] = []
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw in resp:
                line = raw.decode("utf-8", errors="ignore").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if not payload or payload == "[DONE]":
                    break
                try:
                    obj = json.loads(payload)
                    delta = obj["choices"][0].get("delta", {}).get("content") or ""
                except Exception:
                    continue
                if delta:
                    if not first_token_s:
                        first_token_s = time.monotonic() - t0
                    full.append(delta)
                    yield {"event": "chunk", "delta": delta}
        text = "".join(full).strip()
        yield {
            "event": "done",
            "reply": AgentReply(
                text=text,
                backend=self.name,
                latency_s=time.monotonic() - t0,
                first_token_s=first_token_s,
            ),
        }


class RuleBackend(AgentBackend):
    """Deterministic fallback so the voice loop never dead-ends."""

    name = "rule"

    RULES = (
        (("听得到", "能听到", "听见", "听得见", "收到吗"), "听得很清楚呢！我就在你桌边，你说吧。"),
        (("你好", "在吗", "喂", "hello", "嗨"), "在呢在呢，我一直在听。"),
        (("你是谁", "你叫什么"), "我是你的桌面伙伴小星，就守在你桌边。"),
        (("谢谢", "多谢"), "不客气呀，随时叫我。"),
        (("再见", "拜拜", "晚安"), "好，我就在这儿陪着你。"),
    )

    def available(self) -> bool:
        return True

    def ask(
        self,
        user_text: str,
        system_prompt: str = "",
        history: Optional[List[Dict[str, str]]] = None,
        timeout: float = 30.0,
    ) -> AgentReply:
        low = user_text.lower()
        for keys, reply in self.RULES:
            if any(k in low for k in keys):
                return AgentReply(text=reply, backend=self.name)
        return AgentReply(text="我在听，刚刚这句我没太听明白，可以再说一遍吗？", backend=self.name)


class AgentRouter:
    """Unified agent facade: local skills + live context + multi-turn history + streaming LLM."""

    def __init__(self, system_prompt: str = "", prefer: str = "auto", hub_url: str = HUB_BASE_URL):
        self.system_prompt = system_prompt
        self.prefer = prefer
        self.hub = HubContextClient(hub_url)
        self.history: List[Dict[str, str]] = []
        self._history_lock = threading.Lock()
        self.backends: Dict[str, AgentBackend] = {
            "deepseek": DeepSeekBackend(),
            "local_qwen": LocalQwenBackend(),
            "rule": RuleBackend(),
        }
        self.vision = VisionBackend()
        self._intent_router = None
        try:
            from local_llm_router import IntentRouter  # type: ignore

            self._intent_router = IntentRouter()
        except Exception:
            self._intent_router = None

    def close(self) -> None:
        qwen = self.backends.get("local_qwen")
        if isinstance(qwen, LocalQwenBackend):
            qwen.close()

    def _record_turn(self, user_text: str, reply_text: str) -> None:
        with self._history_lock:
            self.history.append({"role": "user", "content": user_text})
            self.history.append({"role": "assistant", "content": reply_text})
            if len(self.history) > 12:
                self.history = self.history[-12:]

    def _get_history(self) -> List[Dict[str, str]]:
        with self._history_lock:
            return list(self.history)

    # ------------------------------------------------------------------ unified skills / actions
    def _try_tool_intent(self, user_text: str) -> Optional[AgentReply]:
        """Handle real-time device, calendar, memory, and proactive-agent intents directly."""
        t0 = time.monotonic()
        t = user_text.strip()
        low = t.lower()

        # 1. Current time / date
        if any(k in t for k in ("几点", "现在时间", "今天几号", "星期几", "周几")):
            now = datetime.datetime.now()
            wd = "一二三四五六日"[now.weekday()]
            reply = f"现在是{now.month}月{now.day}日星期{wd}，{now.strftime('%H点%M分')}。"
            return AgentReply(text=reply, backend="skill.clock", route="skill/time", latency_s=time.monotonic() - t0)

        # 2. Today's calendar / schedule
        if any(k in t for k in ("日历", "日程", "安排", "待办", "提醒", "会议")) and not any(
            k in t for k in ("打开日历", "切到日历", "看日历")
        ):
            calendar = self.hub.get_calendar()
            actions = [{"type": "switch_room", "room": "calendar"}]
            if calendar is None:
                reply = "暂时无法读取日历，请稍后再试。"
            elif calendar.get("private"):
                reply = "隐私模式已开启，日程内容已隐藏。"
                actions = []
            elif not calendar.get("configured"):
                reply = "日历还没有配对，请先连接桌面端。"
            elif not calendar.get("last_synced"):
                reply = "还没有收到桌面端的日程，请等待首次同步。"
            else:
                today = datetime.date.today().isoformat()
                todays = sorted((e for e in calendar["events"] if e["date"] == today),
                                key=lambda event: event["start_time"])
                if calendar.get("online"):
                    prefix = ""
                elif calendar.get("stale"):
                    prefix = "日历离线且缓存已过期，请重新连接电脑核对。以下是旧缓存记录。"
                else:
                    prefix = "日历离线，以下是上次同步的记录。"
                if todays:
                    items = "、".join(f"{e['start_time']}{e['title']}" for e in todays[:3])
                    reply = f"{prefix}今天有{len(todays)}项安排，{items}。"
                else:
                    reply = prefix + "今天日历上暂时没有安排。"
            return AgentReply(
                text=reply,
                backend="skill.calendar",
                route="skill/calendar",
                latency_s=time.monotonic() - t0,
                emotion="HAPPY",
                actions=actions,
            )

        # 3. Remember a note into long-term memory
        m_mem = re.search(r"(?:帮我)?(?:记住|记一下|备忘)[：:，, ]*(.+)", t)
        if m_mem:
            note = m_mem.group(1).strip()
            if note:
                return AgentReply(
                    text=f"记下来啦：{note}。",
                    backend="skill.memory",
                    route="skill/memory_add",
                    latency_s=time.monotonic() - t0,
                    emotion="HAPPY",
                    actions=[{"type": "add_memory", "text": note, "agent": "语音记忆"}],
                )

        # 4. Ask about current PC work context / recent memory
        if any(k in t for k in ("我在干嘛", "我在做什么", "刚才在看", "工作状态", "电脑上", "最近记了什么")):
            snap = self.hub.get_snapshot()
            win = snap.get("window_title") or "桌面"
            mem = snap.get("memory_journal") or []
            latest = mem[0].get("text", "") if mem and isinstance(mem[0], dict) else ""
            if snap.get("connected_pc"):
                reply = f"你刚才在看{win}。" + (f"最近记录是：{latest[:24]}。" if latest else "")
            elif latest:
                reply = f"电脑暂时没连上，不过我记得最近一条记录是：{latest[:28]}。"
            else:
                reply = "电脑端暂时没同步画面，连上后我就能实时帮你留意工作状态。"
            return AgentReply(
                text=reply,
                backend="skill.context",
                route="skill/pc_context",
                latency_s=time.monotonic() - t0,
            )

        # Speech may navigate to the offer, but cannot stand in for a touch.
        if any(k in t for k in ("批准", "同意", "就这么办", "执行吧", "拒绝", "取消这个建议", "不用了", "算了")):
            return AgentReply(
                text="请在触屏上核对当前建议，再选择批准或拒绝。",
                backend="skill.proposal", route="skill/review",
                latency_s=time.monotonic() - t0,
                actions=[{"type": "switch_room", "room": "now"}],
            )

        # 6. Dispatch background Agent task (DSH / PC Agent)
        m_task = re.search(r"(?:帮我|请)(?:后台|去)?(?:查一下|整理|总结|分析|搜索|生成)(.+)", t)
        if m_task and len(t) >= 8:
            prompt = t
            return AgentReply(
                text="请在触屏上确认任务内容，批准后才能派发。",
                backend="skill.task",
                route="skill/dispatch_task",
                latency_s=time.monotonic() - t0,
                emotion="HAPPY",
                actions=[
                    {"type": "dispatch_task", "prompt": prompt},
                    {"type": "switch_room", "room": "now"},
                ],
            )

        # 7. UI room switching
        room_map = (
            (("主页", "首页", "此刻", "回来"), "now", "好，回到主界面了。"),
            (("打开日历", "切到日历", "看日历"), "calendar", "好，切到日历页了。"),
            (("收件箱", "任务", "任务列表"), "inbox", "好，这是当前的任务收件箱。"),
            (("记忆", "投屏", "桌面画面"), "memory", "好，切到记忆与投屏页了。"),
            (("设置", "硬件", "设备状态", "具身"), "hw", "好，打开系统与硬件设置页了。"),
        )
        for keys, room_id, reply in room_map:
            if any(k in t for k in keys):
                return AgentReply(
                    text=reply,
                    backend="skill.ui",
                    route=f"skill/room:{room_id}",
                    latency_s=time.monotonic() - t0,
                    actions=[{"type": "switch_room", "room": room_id}],
                )

        # 8. Camera multimodal vision ("看看我手里拿的什么 / 桌子上有什么 / 我今天怎么样")
        vision_triggers = (
            "你看看", "帮我看看", "看一眼", "看看我", "看看前面", "看看镜头",
            "手里拿", "手上拿", "拿着什么", "拿的是什么", "桌子上有什么",
            "眼前是什么", "我背后", "我气色", "我看起来", "摄像头看到", "你看到什么",
        )
        if any(k in t for k in vision_triggers) and not any(k in t for k in ("日历", "日程", "电脑桌面", "桌面画面", "投屏")):
            jpeg = self.hub.get_camera_snapshot(timeout=2.5)
            fstate = self.hub.get_follow_status()
            tr = fstate.get("tracker") or {}
            if jpeg and self.vision.available():
                try:
                    desc = self.vision.describe(jpeg, t, timeout=12.0)
                    if desc:
                        return AgentReply(
                            text=desc,
                            backend="vision.glm4v",
                            route="skill/camera_vision",
                            latency_s=time.monotonic() - t0,
                            emotion="SURPRISED",
                            actions=[{"type": "servo", "action": "nod"}],
                        )
                except Exception:
                    pass
            # Edge offline fallback via on-board YuNet face tracker
            if tr.get("state") == "locked":
                w = float(tr.get("w") or 0)
                dist_hint = "离镜头挺近的" if w >= 145 else "正端正坐在我前面"
                reply = f"现在离线看不清细节，不过端侧视觉看到你{dist_hint}呢。"
            elif jpeg:
                reply = "摄像头画面正常，不过现在离线暂时认不出具体物体，画面里目前没看到正脸。"
            else:
                reply = "摄像头暂时没有传回画面，我先帮你检查一下连接。"
            return AgentReply(
                text=reply,
                backend="vision.edge_yunet",
                route="skill/camera_edge_fallback",
                latency_s=time.monotonic() - t0,
            )

        # 9. Face follow & rich servo choreography
        if any(k in t for k in ("跟着我", "人脸跟随", "追踪我", "一直看着我", "开启跟随", "打开跟随")):
            return AgentReply(
                text="好呀，我已经开启人脸跟随，会一直转头看着你！",
                backend="skill.follow",
                route="skill/follow_on",
                latency_s=time.monotonic() - t0,
                emotion="HAPPY",
                actions=[{"type": "face_follow", "enabled": True}],
            )
        if any(k in t for k in ("别跟着我", "停止跟随", "关闭跟随", "不要转了", "别转头")):
            return AgentReply(
                text="好，我先停止跟随，乖乖保持不动。",
                backend="skill.follow",
                route="skill/follow_off",
                latency_s=time.monotonic() - t0,
                actions=[{"type": "face_follow", "enabled": False}],
            )
        if any(k in t for k in ("跳个舞", "跳舞", "摇摇头", "晃晃头", "开心一下", "卖个萌")):
            return AgentReply(
                text="嘿嘿，看我给你晃晃头跳个桌面小舞！",
                backend="skill.servo",
                route="skill/servo_dance",
                latency_s=time.monotonic() - t0,
                emotion="HAPPY",
                actions=[{"type": "servo", "action": "dance"}],
            )
        if any(k in t for k in ("看看四周", "巡视一下", "左右看看", "张望一下")):
            return AgentReply(
                text="我左右帮你巡视一圈，一切安全！",
                backend="skill.servo",
                route="skill/servo_scan",
                latency_s=time.monotonic() - t0,
                emotion="SURPRISED",
                actions=[{"type": "servo", "action": "scan"}],
            )
        if any(k in t for k in ("打开桌面", "开启桌面", "看看桌面", "桌面画面", "看电脑屏幕")):
            return AgentReply(
                text="好，已经帮你把桌面画面切出来了。",
                backend="skill.desktop",
                route="skill/open_desktop",
                latency_s=time.monotonic() - t0,
                emotion="HAPPY",
                actions=[{"type": "open_desktop"}],
            )

        # 10. Volume & Servo & Sleep/Privacy control
        if any(k in t for k in ("声音大一点", "大声点", "调大音量", "音量加")):
            return AgentReply(
                text="好，我把声音调大一点。",
                backend="skill.audio",
                route="skill/volume_up",
                latency_s=time.monotonic() - t0,
                actions=[{"type": "volume_delta", "delta": 14}],
            )
        if any(k in t for k in ("声音小一点", "小声点", "调小音量", "音量减")):
            return AgentReply(
                text="好，我轻声一点。",
                backend="skill.audio",
                route="skill/volume_down",
                latency_s=time.monotonic() - t0,
                actions=[{"type": "volume_delta", "delta": -14}],
            )
        if any(k in t for k in ("向左转", "看左边", "左转")):
            return AgentReply(
                text="看左边啦。",
                backend="skill.servo",
                route="skill/servo_left",
                latency_s=time.monotonic() - t0,
                actions=[{"type": "servo", "action": "left"}],
            )
        if any(k in t for k in ("向右转", "看右边", "右转")):
            return AgentReply(
                text="看右边啦。",
                backend="skill.servo",
                route="skill/servo_right",
                latency_s=time.monotonic() - t0,
                actions=[{"type": "servo", "action": "right"}],
            )
        if any(k in t for k in ("看我", "回正", "转回来")):
            return AgentReply(
                text="我转回来啦。",
                backend="skill.servo",
                route="skill/servo_center",
                latency_s=time.monotonic() - t0,
                emotion="HAPPY",
                actions=[{"type": "servo", "action": "center"}],
            )
        if any(k in t for k in ("休息吧", "去睡觉", "休眠", "隐私模式", "背过身")):
            return AgentReply(
                text="好，我先转过身眯一会儿，挥手或叫我就能唤醒我。",
                backend="skill.state",
                route="skill/sleep",
                latency_s=time.monotonic() - t0,
                emotion="SLEEPY",
                actions=[{"type": "set_character_state", "state": "SLEEPING"}],
            )

        _ = low
        return None

    def _build_context_hint(self) -> str:
        snap = self.hub.get_snapshot()
        parts: List[str] = [time.strftime("%H:%M")]
        win = snap.get("window_title")
        if snap.get("connected_pc") and win:
            parts.append(f"桌面:{str(win)[:18]}")
        tasks = snap.get("taskboard") or []
        active_tasks = [t for t in tasks if str(t.get("status", "")).lower() in ("running", "queued")]
        if active_tasks:
            parts.append(f"进行中任务{len(active_tasks)}项")
        return "，".join(parts)

    def decide(self, user_text: str) -> Dict[str, str]:
        if self._intent_router is None:
            return {"target": "local_fast", "reason": "router_unavailable"}
        decision = self._intent_router.route(user_text)
        return {"target": decision.target, "reason": decision.reason}

    def _order(self, target: str) -> List[str]:
        if self.prefer != "auto":
            return [self.prefer, "deepseek", "local_qwen", "rule"]
        # Edge-cloud hybrid: prefer fast streaming DeepSeek online; seamlessly fall back
        # to on-board Qwen2.5-1.5B (`local_qwen`) and deterministic rules when offline.
        if target == "local_only":
            return ["local_qwen", "rule"]
        return ["deepseek", "local_qwen", "rule"]

    def ask_stream(self, user_text: str, timeout: float = 35.0) -> Iterator[Dict[str, Any]]:
        """Yields `{"event": "sentence", "text": "..."}` as sentences complete, then `{"event": "done", "reply": AgentReply}`."""
        tool_reply = self._try_tool_intent(user_text)
        if tool_reply is not None:
            for act in tool_reply.actions:
                self.hub.execute_action(act)
            local_only = tool_reply.backend == "skill.calendar"
            if not local_only:
                self._record_turn(user_text, tool_reply.text)
            yield {"event": "sentence", "text": tool_reply.text, "local_only": local_only}
            yield {"event": "done", "reply": tool_reply}
            return

        route = self.decide(user_text)
        target = route["target"]
        history = self._get_history()
        context_hint = self._build_context_hint()
        errors: List[str] = []

        for name in self._order(target):
            backend = self.backends[name]
            if not backend.available():
                errors.append(f"{name}: unavailable")
                continue
            try:
                buf = ""
                final_reply: Optional[AgentReply] = None
                if isinstance(backend, LocalQwenBackend):
                    stream = backend.ask_stream(
                        user_text,
                        system_prompt=self.system_prompt,
                        history=history,
                        timeout=timeout,
                        context_hint=context_hint,
                    )
                else:
                    prompt_sys = self.system_prompt + (f"（当前环境：{context_hint}）" if context_hint else "")
                    stream = backend.ask_stream(
                        user_text,
                        system_prompt=prompt_sys,
                        history=history,
                        timeout=timeout,
                    )
                for item in stream:
                    ev = item.get("event")
                    if ev == "chunk":
                        buf += item.get("delta", "")
                        # Hold back any incomplete [ACT:...] tag so it is never spoken aloud
                        if "[ACT:" in buf and "]" not in buf[buf.rfind("[ACT:"):]:
                            continue
                        clean_buf, _ = extract_action_tags(buf)
                        sents, rem = split_complete_sentences(clean_buf)
                        if sents:
                            buf = rem
                            for s in sents:
                                yield {"event": "sentence", "text": s}
                    elif ev == "done":
                        final_reply = item["reply"]
                clean_rem, _ = extract_action_tags(buf)
                if clean_rem.strip():
                    yield {"event": "sentence", "text": clean_rem.strip()}
                if final_reply is not None:
                    clean_full, inline_actions = extract_action_tags(final_reply.text)
                    final_reply.text = clean_full
                    if inline_actions:
                        final_reply.actions.extend(inline_actions)
                        for act in inline_actions:
                            self.hub.execute_action(act)
                    final_reply.route = f"{target}/{route['reason']}"
                    self._record_turn(user_text, final_reply.text)
                    yield {"event": "done", "reply": final_reply}
                    return
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}: {type(exc).__name__}: {exc}")

        raise RuntimeError("all agent backends failed: " + "; ".join(errors))

    def ask(self, user_text: str, timeout: float = 35.0) -> AgentReply:
        final_reply: Optional[AgentReply] = None
        for item in self.ask_stream(user_text, timeout=timeout):
            if item.get("event") == "done":
                final_reply = item["reply"]
        if final_reply is None:
            raise RuntimeError("agent stream produced no final reply")
        return final_reply

    def status(self) -> Dict[str, bool]:
        st = {name: backend.available() for name, backend in self.backends.items()}
        st["vision_glm4v"] = self.vision.available()
        return st

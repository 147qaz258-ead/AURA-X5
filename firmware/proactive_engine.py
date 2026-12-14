"""AURA-X5 Board-Side Proactive Proposal & Approval Engine (Violoop-style Loop).

Runs exclusively on the RDK X5 board:
  1. Accepts lightweight screen/window/OCR context observations from the paired PC
     or onboard vision/OCR pipeline (zero PC AI compute).
  2. Uses board-side DeepSeek API (via /etc/whale01.env) to turn raw context into
     a structured, human-gated ActionProposal (`create_calendar_event`, `dispatch_dsh`,
     `pc_safe_mouse_demo`, `pc_mouse_click`, `copy_clipboard`, `notify_only`).
  3. Persists proposals on the board and synchronizes approval state across:
     - 7-inch HDMI touchscreen (`ui_decision`)
     - SEN0202 gesture & voice skills (`_execute_hub_action`)
     - PC lightweight management panel (`/api/proactive/*`)
  4. Executes `dispatch_dsh` tasks directly on the RDK X5 using board-hosted
     `@deepseek-ai/dsh`, and coordinates PC-side execution + completion receipts
     for calendar writes and approval-gated mouse/clipboard actions.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Optional
import urllib.error
import urllib.request
import uuid

if __package__:
    from .capability_registry import BoardCapabilityRegistry, CapabilityDescriptor
    from .local_llm_router import HobotLlamaClient, LocalLLMUnavailableError
else:
    from capability_registry import BoardCapabilityRegistry, CapabilityDescriptor
    from local_llm_router import HobotLlamaClient, LocalLLMUnavailableError

CST = timezone(timedelta(hours=8))
STORE_AAD = b"aura-proposals-store/1"


def local_timezone():
    """Return configured timezone (via AURA_TZ_OFFSET_MINUTES) or host local timezone."""
    raw_offset = os.environ.get("AURA_TZ_OFFSET_MINUTES", "").strip()
    if raw_offset:
        try:
            minutes = int(raw_offset)
            if -720 <= minutes <= 840:
                return timezone(timedelta(minutes=minutes))
        except ValueError:
            pass
    return datetime.now().astimezone().tzinfo or CST


def explicit_start(text: str, now: datetime) -> datetime | None:
    """Conservative local parsing. Missing or competing dates/times require review."""
    dates = re.findall(r"今天|明天|后天|(?:\d{4}[-年/])?\d{1,2}[-月/]\d{1,2}日?", text)
    times = re.findall(r"(?<!\d)(上午|下午|晚上)?\s*(\d{1,2})(?:[:：](\d{2})|[点时](半|\d{1,2})?)(?!\d)", text)
    if len(dates) != 1 or len(times) != 1:
        return None
    date = dates[0]
    period, hour, minutes, part = times[0]
    try:
        offset = {"今天": 0, "明天": 1, "后天": 2}.get(date)
        if offset is not None:
            day = now + timedelta(days=offset)
        else:
            fields = [int(value) for value in re.findall(r"\d+", date)]
            day = now.replace(year=fields[0] if len(fields) == 3 else now.year,
                              month=fields[-2], day=fields[-1])
        h = int(hour)
        if period in ("下午", "晚上") and 1 <= h < 12:
            h += 12
        if period == "上午" and h > 12:
            return None
        return day.replace(hour=h, minute=30 if part == "半" else int(minutes or part or 0),
                           second=0, microsecond=0)
    except ValueError:
        return None

ALLOWED_ACTION_TYPES = (
    "create_calendar_event",
    "dispatch_dsh",
    "pc_safe_mouse_demo",
    "pc_mouse_click",
    "copy_clipboard",
    "notify_only",
)

PC_EXECUTED_ACTIONS = {
    "create_calendar_event",
    "pc_safe_mouse_demo",
    "pc_mouse_click",
    "copy_clipboard",
}

EDITABLE_PAYLOAD_FIELDS: dict[str, tuple[str, ...]] = {
    "create_calendar_event": ("title", "start_at", "end_at", "summary"),
    "dispatch_dsh": ("prompt",),
    "pc_safe_mouse_demo": ("reason",),
    "pc_mouse_click": (),
    "copy_clipboard": ("clipboard_text",),
    "notify_only": (),
}

PROPOSAL_STATUSES = (
    "pending_approval",
    "approved",
    "running_on_board",
    "executed",
    "rejected",
    "failed",
)


def load_env_file(path: str | Path = "/etc/whale01.env") -> dict[str, str]:
    """Read KEY=VALUE pairs from board env file without logging or mutating global secrets."""
    values: dict[str, str] = {}
    p = Path(path)
    if not p.is_file():
        return values
    try:
        for raw_line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                values[key] = val
    except OSError:
        return values
    return values


def _now_iso() -> str:
    return datetime.now(local_timezone()).isoformat(timespec="seconds")


@dataclass
class ProactiveProposal:
    id: str
    title: str
    summary: str
    category: str
    action_type: str
    action_label: str
    action_payload: dict[str, Any] = field(default_factory=dict)
    source: str = "pc_panel"
    window_title: str = ""
    process_name: str = ""
    context_preview: str = ""
    provider: str = "rdk_deepseek"
    status: str = "pending_approval"
    approved_by: Optional[str] = None
    result_text: str = ""
    dsh_output: str = ""
    error_detail: str = ""
    audit_events: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=_now_iso)
    updated_at: str = field(default_factory=_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ProactiveEngine:
    """Thread-safe board-side proactive analyzer, approval queue, and DSH executor."""

    def __init__(
        self,
        store_path: str | Path = "/opt/aura_x5/data/proactive_proposals.json",
        env_file: str | Path = "/etc/whale01.env",
        dsh_bin: str = "/opt/node/bin/dsh",
        dsh_patch: str = "/opt/aura_x5/config/dsh-providers.patch.yml",
        dsh_home: str = "/opt/aura_x5/data/dsh",
        on_update: Optional[Callable[[ProactiveProposal], None]] = None,
        max_items: int = 40,
        auto_dedupe_window_s: float = 45.0,
        storage_cipher=None,
        allow_cloud: bool = False,
        prefer_local_llm: bool = True,
        local_llm_client: Any = None,
    ) -> None:
        self.store_path = Path(store_path)
        self.env_file = Path(env_file)
        self.dsh_bin = dsh_bin
        self.dsh_patch = dsh_patch
        self.dsh_home = dsh_home
        self.on_update = on_update
        self.max_items = max_items
        self.auto_dedupe_window_s = auto_dedupe_window_s
        self.storage_cipher = storage_cipher
        self.allow_cloud = allow_cloud
        self.prefer_local_llm = prefer_local_llm
        self.local_llm_client = local_llm_client
        self._lock = threading.RLock()
        self._proposals: list[ProactiveProposal] = []
        self._last_auto_fp: str = ""
        self._last_auto_ts: float = 0.0
        self.capabilities = BoardCapabilityRegistry()
        self.capabilities.register(
            CapabilityDescriptor(
                id="cap.board.dispatch_dsh",
                name="板端 DSH 任务执行",
                category="cloud",
                risk_level="external",
                description="在 RDK X5 本地运行 @deepseek-ai/dsh 执行已批准任务",
                handler=self._cap_run_dsh,
                requires_approval=True,
            )
        )
        self.capabilities.register(
            CapabilityDescriptor(
                id="cap.device.notify",
                name="确认轻提醒",
                category="hardware",
                risk_level="read",
                description="记录用户已阅的轻量提醒通知",
                handler=lambda args, ctx: {"ok": True, "message": f"已由 {ctx.get('approved_by') or 'user'} 确认"},
            )
        )
        self._load()

    @staticmethod
    def _append_audit(proposal: ProactiveProposal, stage: str, actor: str = "", detail: str = "") -> None:
        proposal.audit_events.append({
            "stage": stage,
            "at": _now_iso(),
            "actor": actor,
            "detail": detail[:240],
        })
        if len(proposal.audit_events) > 16:
            proposal.audit_events = proposal.audit_events[-16:]

    def _cap_run_dsh(self, args: dict[str, Any], _ctx: dict[str, Any]) -> dict[str, Any]:
        prompt = str(args.get("prompt") or "").strip()
        started = time.monotonic()
        env = dict(os.environ)
        env.update(load_env_file(self.env_file))
        env["PATH"] = f"/opt/node/bin:/usr/local/bin:/usr/bin:/bin:{env.get('PATH', '')}"
        env["HOME"] = "/root"
        env["DSH_HOME"] = self.dsh_home
        proc = subprocess.run(
            [self.dsh_bin, "--profile", "headless", "--patch", self.dsh_patch, prompt],
            capture_output=True,
            text=True,
            timeout=90,
            env=env,
        )
        elapsed_ms = int((time.monotonic() - started) * 1000)
        return {
            "ok": proc.returncode == 0 and bool((proc.stdout or "").strip()),
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "").strip(),
            "stderr": (proc.stderr or "").strip(),
            "elapsed_ms": elapsed_ms,
        }

    def _load(self) -> None:
        if not self.store_path.is_file():
            return
        try:
            data = self.store_path.read_bytes()
            if self.storage_cipher is not None:
                data = self.storage_cipher.decrypt(data[:12], data[12:], STORE_AAD)
            raw = json.loads(data)
            if isinstance(raw, list):
                loaded: list[ProactiveProposal] = []
                for item in raw[: self.max_items]:
                    if isinstance(item, dict) and item.get("id") and item.get("title"):
                        loaded.append(ProactiveProposal(**{
                            k: v for k, v in item.items()
                            if k in ProactiveProposal.__dataclass_fields__
                        }))
                self._proposals = loaded
        except Exception:
            if self.storage_cipher is not None:
                raise
            self._proposals = []

    def _save_locked(self) -> None:
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps([p.to_dict() for p in self._proposals[: self.max_items]], ensure_ascii=False).encode()
        if self.storage_cipher is not None:
            nonce = secrets.token_bytes(12)
            data = nonce + self.storage_cipher.encrypt(nonce, data, STORE_AAD)
        with tempfile.NamedTemporaryFile(dir=self.store_path.parent, delete=False) as output:
            tmp = Path(output.name)
            try:
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
                output.close()
                tmp.replace(self.store_path)
            finally:
                tmp.unlink(missing_ok=True)

    def _snapshot_locked(self) -> list[dict[str, Any]]:
        return [p.to_dict() for p in self._proposals]

    def _restore_locked(self, snapshot: list[dict[str, Any]]) -> None:
        self._proposals = [ProactiveProposal(**item) for item in snapshot]

    @staticmethod
    def _valid_iso_datetime(value: str) -> bool:
        raw = value.strip()
        if not raw or "T" not in raw:
            return False
        try:
            datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return False
        return True

    def _notify(self, proposal: ProactiveProposal) -> None:
        if self.on_update is not None:
            try:
                self.on_update(proposal)
            except Exception:
                pass

    def _get_secret(self, key: str) -> str:
        val = os.environ.get(key, "").strip()
        if val:
            return val
        return load_env_file(self.env_file).get(key, "").strip()

    def list_proposals(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            return [p.to_dict() for p in self._proposals[: max(1, min(limit, self.max_items))]]

    def active_pending(self) -> Optional[ProactiveProposal]:
        with self._lock:
            for p in self._proposals:
                if p.status == "pending_approval":
                    return p
            return None

    def get_proposal(self, proposal_id: str) -> Optional[ProactiveProposal]:
        with self._lock:
            for p in self._proposals:
                if p.id == proposal_id:
                    return p
            return None

    def observe(
        self,
        window_title: str,
        process_name: str = "",
        text_excerpt: str = "",
        source: str = "pc_panel",
        force: bool = False,
        preferred_action: str = "",
    ) -> dict[str, Any]:
        """Analyze observed context on the board and enqueue a proactive proposal."""
        w_title = str(window_title or "").strip()[:160]
        p_name = str(process_name or "").strip()[:80]
        excerpt = str(text_excerpt or "").strip()[:2400]
        if not w_title and not excerpt:
            raise ValueError("观察上下文不能为空（需提供窗口标题或页面文本）")

        fp = hashlib.sha256(f"{w_title}|{p_name}|{excerpt[:400]}".encode("utf-8")).hexdigest()[:16]
        now_m = time.monotonic()
        if not force and source in ("auto_watch", "screen_ocr"):
            with self._lock:
                if fp == self._last_auto_fp and (now_m - self._last_auto_ts) < self.auto_dedupe_window_s:
                    return {"ok": True, "skipped": True, "reason": "duplicate_within_cooldown"}
                self._last_auto_fp = fp
                self._last_auto_ts = now_m

        analyzed = self._analyze_on_board(
            window_title=w_title,
            process_name=p_name,
            text_excerpt=excerpt,
            preferred_action=preferred_action,
        )

        proposal = ProactiveProposal(
            id=f"prop-{int(time.time())}-{uuid.uuid4().hex[:6]}",
            title=str(analyzed["title"])[:80],
            summary=str(analyzed["summary"])[:320],
            category=str(analyzed.get("category") or "general")[:32],
            action_type=analyzed["action_type"],
            action_label=str(analyzed.get("action_label") or "确认执行")[:24],
            action_payload=dict(analyzed.get("action_payload") or {}),
            source=str(source or "pc_panel")[:32],
            window_title=w_title,
            process_name=p_name,
            context_preview=excerpt[:220],
            provider=str(analyzed.get("provider") or "rdk_deepseek"),
            status="pending_approval",
            error_detail=str(analyzed.get("error_detail") or ""),
        )

        with self._lock:
            snapshot = self._snapshot_locked()
            try:
                self._proposals.insert(0, proposal)
                self._proposals = self._proposals[: self.max_items]
                self._save_locked()
            except OSError:
                self._restore_locked(snapshot)
                raise

        self._notify(proposal)
        return {"ok": True, "skipped": False, "proposal": proposal.to_dict()}

    def update_proposal(
        self,
        proposal_id: str,
        action_payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Allow filling/fixing missing parameters on a pending proposal before approval."""
        if not isinstance(action_payload, dict):
            raise ValueError("invalid action_payload")
        with self._lock:
            target = self.get_proposal(proposal_id)
            if target is None:
                return {"ok": False, "error": "proposal_not_found"}
            if target.status != "pending_approval":
                return {"ok": False, "error": "proposal_not_editable"}
            allowed = EDITABLE_PAYLOAD_FIELDS.get(target.action_type, ())
            if not allowed:
                return {"ok": False, "error": "action_not_editable"}
            snapshot = self._snapshot_locked()
            merged = dict(target.action_payload)
            for field_name in allowed:
                if field_name in action_payload:
                    val = action_payload[field_name]
                    if not isinstance(val, str):
                        return {"ok": False, "error": f"invalid_{field_name}"}
                    merged[field_name] = val.strip()[:1200]
            if target.action_type == "create_calendar_event":
                start_at = str(merged.get("start_at") or "").strip()
                if start_at and not self._valid_iso_datetime(start_at):
                    return {"ok": False, "error": "日程时间格式无效"}
                if not str(merged.get("title") or "").strip():
                    return {"ok": False, "error": "日程标题不能为空"}
                if start_at and target.title.startswith("待补日期或时间"):
                    target.title = target.title.replace("待补日期或时间", "待办日程", 1)
            try:
                target.action_payload = merged
                target.updated_at = _now_iso()
                self._save_locked()
            except OSError:
                self._restore_locked(snapshot)
                raise
        self._notify(target)
        return {"ok": True, "proposal": target.to_dict()}

    def _analyze_on_board(
        self,
        window_title: str,
        process_name: str,
        text_excerpt: str,
        preferred_action: str = "",
    ) -> dict[str, Any]:
        local_error = ""
        if self.prefer_local_llm:
            try:
                return self._call_local_qwen_proposal(
                    window_title=window_title,
                    process_name=process_name,
                    text_excerpt=text_excerpt,
                    preferred_action=preferred_action,
                )
            except Exception as exc:
                local_error = f"Local Qwen2.5-1.5B fallback: {type(exc).__name__}"
        if not self.allow_cloud:
            fallback = self._heuristic_proposal(window_title, text_excerpt, preferred_action)
            if local_error:
                fallback["error_detail"] = local_error
            return fallback
        api_key = self._get_secret("DEEPSEEK_API_KEY")
        if api_key:
            try:
                return self._call_deepseek_proposal(
                    api_key=api_key,
                    window_title=window_title,
                    process_name=process_name,
                    text_excerpt=text_excerpt,
                    preferred_action=preferred_action,
                )
            except Exception as exc:
                fallback = self._heuristic_proposal(window_title, text_excerpt, preferred_action)
                fallback["error_detail"] = f"DeepSeek API fallback: {type(exc).__name__}: {exc}"
                return fallback
        fallback = self._heuristic_proposal(window_title, text_excerpt, preferred_action)
        fallback["error_detail"] = local_error or "DEEPSEEK_API_KEY missing in board environment"
        return fallback

    @staticmethod
    def _extract_json_object(raw_text: str) -> dict[str, Any]:
        text = (raw_text or "").strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S).strip()
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError("local LLM response did not contain a JSON object")
        parsed = json.loads(text[start:end + 1])
        if not isinstance(parsed, dict):
            raise ValueError("local LLM JSON payload must be an object")
        return parsed

    def _call_local_qwen_proposal(
        self,
        window_title: str,
        process_name: str,
        text_excerpt: str,
        preferred_action: str = "",
    ) -> dict[str, Any]:
        client = self.local_llm_client or HobotLlamaClient(
            timeout_sec=float(os.environ.get("AURA_LOCAL_LLM_TIMEOUT", "4.0"))
        )
        now = datetime.now(local_timezone())
        now_str = now.strftime("%Y-%m-%d %H:%M (%A) %z")
        hint = f"\n偏好动作：{preferred_action}" if preferred_action else ""
        system_prompt = (
            "你是运行在 RDK X5 端侧的离线主动助手（Qwen2.5-1.5B）。"
            "仅输出严格 JSON 对象，不要附加任何解释。\n"
            f"当前时间：{now_str}\n"
            "action_type 只能是 create_calendar_event / dispatch_dsh / pc_safe_mouse_demo / copy_clipboard / notify_only。\n"
            "如果是日程且原文缺少明确日期或时间，start_at 必须为空字符串，严禁编造。\n"
            "字段：title(<=22字), summary(<=90字), category, action_type, action_label(<=10字), action_payload。"
        )
        user_msg = (
            f"窗口：{window_title or '(未知)'} ({process_name or 'unknown'})\n"
            f"内容：{text_excerpt[:600] or '(仅标题)'}{hint}"
        )
        raw = client.chat(user_msg, system_prompt=system_prompt, max_tokens=260)
        parsed = self._extract_json_object(raw)
        normalized = self._normalize_proposal_payload(parsed, provider="rdk_qwen2.5_1.5b")
        # Anti-hallucination guard: deterministic date/time check overrides fabricated timestamps.
        if normalized["action_type"] == "create_calendar_event":
            combined = f"{window_title} {text_excerpt}"
            det_start = explicit_start(combined, now)
            if det_start is None:
                normalized["action_payload"]["start_at"] = ""
                if not normalized["title"].startswith("待补日期或时间"):
                    normalized["title"] = f"待补日期或时间 · {normalized['title'][:16]}"
            elif not self._valid_iso_datetime(str(normalized["action_payload"].get("start_at") or "")):
                normalized["action_payload"]["start_at"] = det_start.isoformat()
        return normalized

    def _call_deepseek_proposal(
        self,
        api_key: str,
        window_title: str,
        process_name: str,
        text_excerpt: str,
        preferred_action: str = "",
    ) -> dict[str, Any]:
        now = datetime.now(local_timezone())
        now_str = now.strftime("%Y-%m-%d %H:%M (%A) %z")
        hint = f"\n用户指定偏好动作类型（仅作参考）：{preferred_action}" if preferred_action else ""
        system_prompt = (
            "你是运行在地瓜派 RDK X5 板端的主动式桌面智能体（Violoop 范式：Kill the Prompt）。"
            "你看到用户电脑上的窗口标题与页面文本后，必须输出严格 JSON 对象，给出 1 条最有用、最直接的主动可执行提案。\n"
            f"当前本地时间：{now_str}\n"
            "允许的 action_type（只能选其一）：\n"
            "1. create_calendar_event：当上下文出现会议、截止日期、提醒、面试、答辩、约会或具体时间安排时使用。"
            "action_payload 必须包含 title, start_at (ISO8601带+08:00), end_at (ISO8601带+08:00), summary。\n"
            "2. dispatch_dsh：当上下文出现代码报错、调研问题、长文档整理或需要板端 DSH 智能体后台分析回答时使用。"
            "action_payload 必须包含 prompt（发给板端 DSH 执行的具体指令）。\n"
            "3. pc_safe_mouse_demo：当上下文明确要求验证/演示受控鼠标移动或测试桌面执行通道时使用。"
            "action_payload 包含 reason。\n"
            "4. copy_clipboard：当上下文需要快速草拟一条回复/摘要/命令供用户粘贴时使用。"
            "action_payload 必须包含 clipboard_text。\n"
            "5. notify_only：当只需要轻量提醒无需改动系统时使用。action_payload 可为空对象。\n"
            "输出 JSON 字段：title (<=22字), summary (<=90字), category (schedule|coding|research|communication|system), "
            "action_type, action_label (<=10字按钮文案), action_payload。"
        )
        user_msg = (
            f"窗口标题：{window_title or '(未知)'}\n"
            f"进程名：{process_name or '(未知)'}\n"
            f"观察到的屏幕/文本上下文：\n{text_excerpt or '(无正文，仅窗口标题)'}{hint}"
        )
        body = json.dumps(
            {
                "model": "deepseek-chat",
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_msg},
                ],
                "temperature": 0.2,
                "max_tokens": 500,
                "response_format": {"type": "json_object"},
            },
            ensure_ascii=False,
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://api.deepseek.com/v1/chat/completions",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        content = data["choices"][0]["message"]["content"]
        parsed = json.loads(content)
        return self._normalize_proposal_payload(parsed, provider="rdk_deepseek")

    def _normalize_proposal_payload(self, parsed: dict[str, Any], provider: str) -> dict[str, Any]:
        action_type = str(parsed.get("action_type") or "notify_only").strip()
        if action_type not in ALLOWED_ACTION_TYPES:
            action_type = "notify_only"
        payload = parsed.get("action_payload")
        if not isinstance(payload, dict):
            payload = {}

        if action_type == "create_calendar_event":
            start_at = str(payload.get("start_at") or "")
            end_at = str(payload.get("end_at") or "")
            payload = {
                "title": str(payload.get("title") or parsed.get("title") or "主动识别日程")[:80],
                "start_at": start_at,
                "end_at": end_at,
                "summary": str(payload.get("summary") or parsed.get("summary") or "")[:300],
            }
        elif action_type == "dispatch_dsh":
            payload = {
                "prompt": str(payload.get("prompt") or parsed.get("summary") or parsed.get("title") or "请分析当前任务")[:800],
            }
        elif action_type == "copy_clipboard":
            payload = {
                "clipboard_text": str(payload.get("clipboard_text") or parsed.get("summary") or "")[:1200],
            }
        elif action_type == "pc_safe_mouse_demo":
            payload = {
                "reason": str(payload.get("reason") or "审批后执行安全鼠标演示")[:160],
            }

        default_labels = {
            "create_calendar_event": "写入日历",
            "dispatch_dsh": "交给板端 DSH",
            "pc_safe_mouse_demo": "批准鼠标演示",
            "pc_mouse_click": "批准点击",
            "copy_clipboard": "复制到剪贴板",
            "notify_only": "知道了",
        }
        return {
            "title": str(parsed.get("title") or "板端主动建议")[:80],
            "summary": str(parsed.get("summary") or "检测到新的桌面上下文，等待你的确认。")[:320],
            "category": str(parsed.get("category") or "general")[:32],
            "action_type": action_type,
            "action_label": str(parsed.get("action_label") or default_labels.get(action_type, "确认执行"))[:24],
            "action_payload": payload,
            "provider": provider,
        }

    def _heuristic_proposal(
        self,
        window_title: str,
        text_excerpt: str,
        preferred_action: str = "",
    ) -> dict[str, Any]:
        combined = f"{window_title} {text_excerpt}"
        now = datetime.now(local_timezone())
        if preferred_action == "pc_safe_mouse_demo" or any(k in combined for k in ("鼠标", "光标", "点击测试", "mouse")):
            return self._normalize_proposal_payload(
                {
                    "title": "验证受控鼠标执行通道",
                    "summary": "检测到你希望测试主动审批后的桌面鼠标执行，批准后将执行一次无点击安全轨迹移动并自动复位。",
                    "category": "system",
                    "action_type": "pc_safe_mouse_demo",
                    "action_label": "批准鼠标演示",
                    "action_payload": {"reason": "端到端审批执行验证"},
                },
                provider="board_rule_fallback",
            )
        if preferred_action == "create_calendar_event" or re.search(
            r"(明天|后天|下周|今天|截止|答辩|会议|评审|提交|\d{1,2}[:点时]\d{0,2}|\d{4}-\d{1,2}-\d{1,2})",
            combined,
        ):
            start_dt = explicit_start(combined, now)
            return self._normalize_proposal_payload(
                {
                    "title": ("待办日程" if start_dt else "待补日期或时间") + f" · {window_title[:16] or '屏幕提取'}",
                    "summary": f"识别到时间/安排信息：{text_excerpt[:80] or window_title}",
                    "category": "schedule",
                    "action_type": "create_calendar_event",
                    "action_label": "写入日历",
                    "action_payload": {
                        "title": (text_excerpt or window_title)[:80],
                        "start_at": start_dt.isoformat() if start_dt else "",
                        "summary": text_excerpt[:240] or window_title,
                    },
                },
                provider="board_rule_fallback",
            )
        return self._normalize_proposal_payload(
            {
                "title": f"交给板端 DSH 处理：{window_title[:12] or '当前任务'}",
                "summary": f"建议由板端 DSH 整理并给出下一步建议：{text_excerpt[:70] or window_title}",
                "category": "research",
                "action_type": "dispatch_dsh",
                "action_label": "交给板端 DSH",
                "action_payload": {
                    "prompt": f"根据桌面上下文（窗口：{window_title}）给出3条简洁可执行的下一步建议：\n{text_excerpt[:500]}"
                },
            },
            provider="board_rule_fallback",
        )

    def decide(
        self,
        decision: str,
        proposal_id: Optional[str] = None,
        approved_by: str = "pc_panel",
    ) -> dict[str, Any]:
        """Approve or reject a pending proposal. Triggers board DSH immediately when approved."""
        dec = str(decision or "").strip().lower()
        if dec not in ("approve", "reject"):
            raise ValueError(f"unsupported decision: {decision}")

        target: Optional[ProactiveProposal] = None
        with self._lock:
            if proposal_id:
                target = self.get_proposal(proposal_id)
            else:
                target = self.active_pending()
            if target is None or target.status != "pending_approval":
                return {"ok": False, "error": "no_pending_proposal"}
            if dec == "approve" and target.action_type == "create_calendar_event" and not target.action_payload.get("start_at"):
                return {"ok": False, "error": "日程待补日期或时间"}

            snapshot = self._snapshot_locked()
            try:
                target.approved_by = approved_by
                target.updated_at = _now_iso()

                if dec == "reject":
                    target.status = "rejected"
                    target.result_text = f"已由 {approved_by} 拒绝"
                    self._append_audit(target, "rejected", approved_by, target.result_text)
                    self._save_locked()
                else:
                    self._append_audit(target, "approved", approved_by, target.action_type)
                    if target.action_type == "dispatch_dsh":
                        target.status = "running_on_board"
                        target.result_text = "已批准，地瓜派板端 DSH 正在执行..."
                        self._append_audit(target, "executing", "board_registry", "cap.board.dispatch_dsh")
                        self._save_locked()
                    elif target.action_type == "notify_only":
                        res = self.capabilities.invoke(
                            "cap.device.notify",
                            {"title": target.title},
                            source="proactive_engine",
                            approved_by=approved_by,
                        )
                        target.status = "executed"
                        target.result_text = str(res.get("message") or f"已由 {approved_by} 确认")
                        self._append_audit(target, "verified", approved_by, target.result_text)
                        self._save_locked()
                    else:
                        target.status = "approved"
                        target.result_text = f"已由 {approved_by} 批准，等待 PC 轻量面板执行 {target.action_type}"
                        self._save_locked()
            except OSError:
                self._restore_locked(snapshot)
                raise

        self._notify(target)
        if dec == "approve" and target.action_type == "dispatch_dsh":
            threading.Thread(
                target=self._run_board_dsh_task,
                args=(target.id,),
                daemon=True,
                name=f"aura-dsh-exec-{target.id[-6:]}",
            ).start()

        return {"ok": True, "proposal": target.to_dict()}

    def _run_board_dsh_task(self, proposal_id: str) -> None:
        proposal = self.get_proposal(proposal_id)
        if proposal is None:
            return
        prompt = str(proposal.action_payload.get("prompt") or proposal.summary or proposal.title).strip()
        try:
            res = self.capabilities.invoke(
                "cap.board.dispatch_dsh",
                {"prompt": prompt},
                source="proactive_engine",
                approved_by=proposal.approved_by,
            )
            with self._lock:
                if res.get("ok"):
                    proposal.status = "executed"
                    proposal.dsh_output = str(res.get("stdout") or "")[:3000]
                    proposal.result_text = f"板端 DSH 执行完成（{res.get('elapsed_ms', 0)}ms）"
                    self._append_audit(proposal, "side_effect_recorded", "cap.board.dispatch_dsh", "dsh stdout received")
                    self._append_audit(proposal, "verified", "cap.board.dispatch_dsh", proposal.result_text)
                else:
                    proposal.status = "failed"
                    detail = res.get("stderr") or res.get("stdout") or res.get("error") or f"exit={res.get('returncode')}"
                    proposal.error_detail = str(detail)[:500]
                    reason = res.get("error") or f"exit={res.get('returncode')}"
                    proposal.result_text = f"板端 DSH 执行失败（{reason}）"
                    self._append_audit(proposal, "failed", "cap.board.dispatch_dsh", proposal.error_detail)
                proposal.updated_at = _now_iso()
                self._save_locked()
        except Exception as exc:
            with self._lock:
                proposal.status = "failed"
                proposal.error_detail = f"{type(exc).__name__}: {exc}"
                proposal.result_text = "板端 DSH 执行异常"
                self._append_audit(proposal, "failed", "cap.board.dispatch_dsh", proposal.error_detail)
                proposal.updated_at = _now_iso()
                self._save_locked()
        self._notify(proposal)

    def complete(
        self,
        proposal_id: str,
        ok: bool,
        result_text: str = "",
        executor: str = "pc_panel",
    ) -> dict[str, Any]:
        """Record PC-side execution outcome after human approval."""
        with self._lock:
            target = self.get_proposal(proposal_id)
            if target is None:
                return {"ok": False, "error": "proposal_not_found"}
            if target.status != "approved":
                return {"ok": False, "error": "proposal_not_approved"}
            snapshot = self._snapshot_locked()
            try:
                target.status = "executed" if ok else "failed"
                target.result_text = (result_text or ("执行成功" if ok else "执行失败"))[:400]
                if not ok and not target.error_detail:
                    target.error_detail = target.result_text
                self._append_audit(target, "side_effect_recorded" if ok else "failed", executor, target.result_text)
                if ok:
                    self._append_audit(target, "verified", executor, target.result_text)
                target.updated_at = _now_iso()
                self._save_locked()
            except OSError:
                self._restore_locked(snapshot)
                raise
        self._notify(target)
        return {"ok": True, "proposal": target.to_dict(), "executor": executor}

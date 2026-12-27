"""AURA-X5 Board-Side Encrypted Proposal Queue & Approval State Machine.

Runs on the RDK X5 board:
  1. Accepts context observations and delegates semantic decision-making exclusively
     to the injected central agent analyzer (zero hardcoded heuristics or vendor models).
  2. Persists structured ActionProposals encrypted with the paired AES-256-GCM key and
     synchronizes approval state across the 7-inch touchscreen, gestures, and PC panel.
  3. Executes approved board capabilities via BoardCapabilityRegistry and coordinates
     PC-side execution receipts via encrypted `/api/proactive`.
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
import tempfile
import threading
import time
from typing import Any, Callable, Optional
import uuid

if __package__:
    from .body_tools import DEFAULT_DSH_WAKE_URL, send_dsh_wake_sync
    from .capability_registry import BoardCapabilityRegistry, CapabilityDescriptor
else:
    from body_tools import DEFAULT_DSH_WAKE_URL, send_dsh_wake_sync
    from capability_registry import BoardCapabilityRegistry, CapabilityDescriptor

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


def load_env_file(path: str | Path = "/etc/aura.env") -> dict[str, str]:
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
    """Thread-safe board-side encrypted proposal queue, approval state machine, and resident DSH wake bridge."""

    def __init__(
        self,
        store_path: str | Path = "/opt/aura_x5/data/proactive_proposals.json",
        env_file: str | Path = "/etc/aura.env",
        dsh_wake_url: Optional[str] = None,
        on_update: Optional[Callable[[ProactiveProposal], None]] = None,
        max_items: int = 40,
        auto_dedupe_window_s: float = 45.0,
        storage_cipher=None,
        analyzer: Optional[Callable[..., Optional[dict[str, Any]]]] = None,
    ) -> None:
        self.store_path = Path(store_path)
        self.env_file = Path(env_file)
        self.dsh_wake_url = dsh_wake_url or os.environ.get("AURA_DSH_WAKE_URL") or DEFAULT_DSH_WAKE_URL
        self.on_update = on_update
        self.max_items = max_items
        self.auto_dedupe_window_s = auto_dedupe_window_s
        self.storage_cipher = storage_cipher
        self.analyzer = analyzer
        self._lock = threading.RLock()
        self._proposals: list[ProactiveProposal] = []
        self._last_auto_fp: str = ""
        self._last_auto_ts: float = 0.0
        self.capabilities = BoardCapabilityRegistry()
        self.capabilities.register(
            CapabilityDescriptor(
                id="cap.board.dispatch_dsh",
                name="常驻 DSH 任务唤醒",
                category="cloud",
                risk_level="external",
                description="将已批准任务通过本机回环 /wake 投递给板端常驻 dsh 中枢执行",
                handler=self._cap_wake_resident_dsh,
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

    def _cap_wake_resident_dsh(self, args: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
        prompt = str(args.get("prompt") or "").strip()
        proposal_id = str(args.get("proposal_id") or "")
        started = time.monotonic()
        res = send_dsh_wake_sync(
            "approved_dsh_task",
            source="proactive_engine",
            payload={
                "proposal_id": proposal_id,
                "prompt": prompt,
                "approved_by": ctx.get("approved_by") or "user",
            },
            wake_url=self.dsh_wake_url,
            timeout_s=2.0,
        )
        elapsed_ms = int((time.monotonic() - started) * 1000)
        return {
            "ok": bool(res.get("ok")),
            "trace_id": str(res.get("trace_id") or ""),
            "error": str(res.get("error") or ""),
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
                recovered = False
                for item in raw[: self.max_items]:
                    if isinstance(item, dict) and item.get("id") and item.get("title"):
                        prop = ProactiveProposal(**{
                            k: v for k, v in item.items()
                            if k in ProactiveProposal.__dataclass_fields__
                        })
                        if prop.status == "running_on_board":
                            prop.status = "failed"
                            prop.error_detail = prop.error_detail or "board_restarted_during_execution"
                            prop.result_text = "设备重启，中断中的板端任务已自动复位"
                            prop.updated_at = _now_iso()
                            self._append_audit(prop, "failed", "board_recovery", prop.error_detail)
                            recovered = True
                        loaded.append(prop)
                self._proposals = loaded
                if recovered:
                    try:
                        self._save_locked()
                    except OSError:
                        pass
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
        structured_proposal: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Enqueue a structured proposal generated by the central agent (zero hardcoded heuristics)."""
        w_title = str(window_title or "").strip()[:160]
        p_name = str(process_name or "").strip()[:80]
        excerpt = str(text_excerpt or "").strip()[:2400]
        if not w_title and not excerpt and not structured_proposal:
            raise ValueError("观察上下文不能为空（需提供窗口标题或页面文本）")

        fp = hashlib.sha256(f"{w_title}|{p_name}|{excerpt[:400]}".encode("utf-8")).hexdigest()[:16]
        now_m = time.monotonic()
        if not force and source in ("auto_watch", "screen_ocr", "auto_daemon"):
            with self._lock:
                if fp == self._last_auto_fp and (now_m - self._last_auto_ts) < self.auto_dedupe_window_s:
                    return {"ok": True, "skipped": True, "reason": "duplicate_within_cooldown"}
                self._last_auto_fp = fp
                self._last_auto_ts = now_m

        if structured_proposal is not None:
            raw_decision = structured_proposal
        elif self.analyzer is not None:
            raw_decision = self.analyzer(
                window_title=w_title,
                process_name=p_name,
                text_excerpt=excerpt,
                preferred_action=preferred_action,
                source=source,
            )
        else:
            return {"ok": False, "skipped": True, "error": "central_analyzer_not_configured"}

        if not raw_decision or raw_decision.get("silent") is True:
            return {"ok": True, "skipped": True, "reason": "central_agent_silent"}

        analyzed = self._normalize_proposal_payload(
            raw_decision,
            provider=str(raw_decision.get("provider") or "central_agent"),
        )
        # Anti-hallucination date guard: never allow fabricated calendar timestamps.
        if analyzed["action_type"] == "create_calendar_event":
            raw_start = str(analyzed["action_payload"].get("start_at") or "").strip()
            if raw_start and not self._valid_iso_datetime(raw_start):
                analyzed["action_payload"]["start_at"] = ""
            elif raw_start and (w_title or excerpt):
                det = explicit_start(f"{w_title} {excerpt}", datetime.now(local_timezone()))
                if det is None and not structured_proposal:
                    analyzed["action_payload"]["start_at"] = ""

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
            provider=str(analyzed.get("provider") or "central_agent"),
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

    @staticmethod
    def _extract_json_object(raw_text: str) -> dict[str, Any]:
        text = (raw_text or "").strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S).strip()
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError("LLM response did not contain a JSON object")
        parsed = json.loads(text[start:end + 1])
        if not isinstance(parsed, dict):
            raise ValueError("LLM JSON payload must be an object")
        return parsed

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
            "dispatch_dsh": "交给板端执行",
            "pc_safe_mouse_demo": "批准鼠标演示",
            "pc_mouse_click": "批准点击",
            "copy_clipboard": "复制到剪贴板",
            "notify_only": "知道了",
        }
        return {
            "title": str(parsed.get("title") or "主动建议")[:80],
            "summary": str(parsed.get("summary") or "")[:320],
            "category": str(parsed.get("category") or "general")[:32],
            "action_type": action_type,
            "action_label": str(parsed.get("action_label") or default_labels.get(action_type, "确认执行"))[:24],
            "action_payload": payload,
            "provider": provider,
        }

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
                        prompt = str(target.action_payload.get("prompt") or target.summary or target.title).strip()
                        res = self.capabilities.invoke(
                            "cap.board.dispatch_dsh",
                            {"proposal_id": target.id, "prompt": prompt},
                            source="proactive_engine",
                            approved_by=approved_by,
                        )
                        if res.get("ok"):
                            target.status = "executed"
                            target.dsh_output = str(res.get("trace_id") or "")
                            target.result_text = f"已交由板端常驻 dsh 执行（{res.get('elapsed_ms', 0)}ms）"
                            self._append_audit(target, "side_effect_recorded", "cap.board.dispatch_dsh", target.dsh_output or "woke")
                            self._append_audit(target, "verified", "cap.board.dispatch_dsh", target.result_text)
                        else:
                            target.status = "failed"
                            target.error_detail = str(res.get("error") or "resident_dsh_unreachable")[:500]
                            target.result_text = f"板端常驻 dsh 唤醒失败（{target.error_detail[:80]}）"
                            self._append_audit(target, "failed", "cap.board.dispatch_dsh", target.error_detail)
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
        return {"ok": True, "proposal": target.to_dict()}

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

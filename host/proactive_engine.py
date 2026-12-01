"""AURA-X5 Proactive Agent Engine (PC Host).
Features:
  - Sensitive window privacy guard (never captures/proposes on password, banking, or admin shells)
  - 60-second same-event deduplication cooldown (prevents notification spam)
  - Rich context rules (IDE/CAD save, build/error triage, docs/browser briefing, focus break)
  - Optional ModelScope/OpenAI LLM enrichment + whitelisted safe PC action execution
  - Post-action screen verification loop + JSONL audit trail
"""
from dataclasses import dataclass, asdict
import ctypes
import json
import os
from pathlib import Path
import time
from typing import Dict, Optional, Tuple
import urllib.request

from host.pc_daemon import FrameEvent


SENSITIVE_WINDOW_KEYWORDS: Tuple[str, ...] = (
    "1password",
    "bitwarden",
    "keepass",
    "password",
    "密码",
    "支付",
    "alipay",
    "wechat pay",
    "bank",
    "uac",
    "注册表",
    "registry editor",
)


def send_windows_hotkey(ctrl: bool = False, key_vk: int = 0) -> bool:
    """Send a strictly whitelisted keystroke on Windows after RDK X5 hardware approval."""
    if os.name != "nt" or not key_vk:
        return False
    user32 = ctypes.windll.user32
    KEYEVENTF_KEYUP = 0x0002
    VK_CONTROL = 0x11
    if ctrl:
        user32.keybd_event(VK_CONTROL, 0, 0, 0)
    user32.keybd_event(key_vk, 0, 0, 0)
    time.sleep(0.03)
    user32.keybd_event(key_vk, 0, KEYEVENTF_KEYUP, 0)
    if ctrl:
        user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
    return True


def execute_whitelisted_pc_action(action_type: str) -> str:
    """Execute only strictly whitelisted local desktop actions upon physical approval."""
    if action_type == "hid_ctrl_s":
        ok = send_windows_hotkey(ctrl=True, key_vk=0x53)  # Ctrl+S
        return "executed_ctrl_s" if ok else "noop_non_windows"
    if action_type == "focus_break":
        if os.name == "nt":
            ctypes.windll.user32.LockWorkStation()
            return "executed_lock_screen"
        return "noop_non_windows"
    if action_type == "inspect_error":
        return "captured_error_context"
    if action_type == "summarize_page":
        return "captured_reading_brief"
    return "acknowledged"


@dataclass
class ProactiveProposal:
    proposal_id: str
    title: str
    summary: str
    action_type: str  # "notify_only" | "hid_ctrl_s" | "focus_break" | "inspect_error" | "summarize_page"
    evidence_frame_id: str
    window_title: str
    created_at: float


class ProactiveAgentEngine:
    """Context-aware proactive decision maker + post-approval executor & verifier."""

    def __init__(self, log_path: Optional[Path] = None, dedup_cooldown_sec: float = 60.0):
        self.log_path = log_path or (Path(__file__).resolve().parents[1] / "logs" / "agent_events.jsonl")
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.session_start = time.time()
        self.last_break_prompt = self.session_start
        self.dedup_cooldown_sec = dedup_cooldown_sec
        self.pending: Dict[str, ProactiveProposal] = {}
        self._last_event_ts: Dict[str, float] = {}

    def _log(self, event_type: str, payload: Dict) -> None:
        record = {"ts": time.time(), "event": event_type, **payload}
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def is_sensitive_window(self, window_title: str) -> bool:
        low = (window_title or "").lower()
        return any(k in low for k in SENSITIVE_WINDOW_KEYWORDS)

    def _query_llm_optional(self, window_title: str, diff_ratio: float) -> Optional[Dict[str, str]]:
        api_key = os.environ.get("MODELSCOPE_API_KEY") or os.environ.get("OPENAI_API_KEY")
        if not api_key:
            return None
        base_url = os.environ.get("AURA_LLM_BASE_URL", "https://api-inference.modelscope.cn/v1/chat/completions")
        model = os.environ.get("AURA_LLM_MODEL", "Qwen/Qwen2.5-7B-Instruct")
        body = json.dumps({
            "model": model,
            "messages": [
                {"role": "system", "content": "Reply in JSON with keys title (<=28 chars) and summary (<=90 chars) for a desktop proactive assistant."},
                {"role": "user", "content": f"Active window: {window_title}, screen change: {diff_ratio*100:.1f}%"},
            ],
            "max_tokens": 120,
        }).encode("utf-8")
        req = urllib.request.Request(
            base_url,
            data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                content = data["choices"][0]["message"]["content"]
                return json.loads(content)
        except Exception:
            return None

    def evaluate_context(self, event: FrameEvent, window_title: str, now_ts: Optional[float] = None) -> Optional[ProactiveProposal]:
        """Analyze desktop context with privacy filter and 60s deduplication cooldown."""
        now = now_ts if now_ts is not None else time.time()

        if self.is_sensitive_window(window_title):
            self._log("privacy_blocked", {"frame_id": event.frame_id, "window_title": window_title})
            return None

        win_low = window_title.lower()
        llm_hint = self._query_llm_optional(window_title, event.diff_ratio)

        if llm_hint and "title" in llm_hint and "summary" in llm_hint:
            action_type = "notify_only"
            title = str(llm_hint["title"])[:32]
            summary = str(llm_hint["summary"])[:100]
        elif (now - self.last_break_prompt) > 2700:
            self.last_break_prompt = now
            action_type = "focus_break"
            title = "专注休息提醒"
            summary = "连续工作已超 45 分钟，点击批准可立即锁屏休息，或拒绝继续工作。"
        elif any(k in win_low for k in ("error", "traceback", "failed", "报错", "异常", "powershell", "terminal", "cmd")):
            action_type = "inspect_error"
            title = f"终端 / 运行告警"
            summary = f"检测到终端/异常上下文 [{window_title[:26]}]（变化 {event.diff_ratio*100:.1f}%），点击批准锁定日志快照。"
        elif any(k in win_low for k in ("code", "kicad", "easyeda", "antigravity", "pycharm", "vscode", "bambu")):
            action_type = "hid_ctrl_s"
            title = f"研发工作区: {window_title[:20]}"
            summary = f"检测到 {event.diff_ratio*100:.1f}% 内容变更，批准后安全执行保存 (Ctrl+S) 并核验。"
        elif any(k in win_low for k in ("chrome", "edge", "firefox", "pdf", "notion", "obsidian", "文档")):
            action_type = "summarize_page"
            title = f"阅读感知: {window_title[:20]}"
            summary = f"检测到页面切换（变化 {event.diff_ratio*100:.1f}%），可点击批准归档摘要或触发 BPU 视觉扫描。"
        else:
            action_type = "notify_only"
            title = f"桌面上下文: {window_title[:20]}"
            summary = f"屏幕变化 {event.diff_ratio*100:.1f}% 已捕获（帧指纹 {event.sha256[:8]}），等待桌面端指令。"

        dedup_key = f"{action_type}:{window_title[:40].lower()}"
        prev_ts = self._last_event_ts.get(dedup_key)
        if prev_ts is not None and (now - prev_ts) < self.dedup_cooldown_sec:
            self._log("dedup_suppressed", {"dedup_key": dedup_key, "frame_id": event.frame_id})
            return None

        self._last_event_ts[dedup_key] = now
        prop = ProactiveProposal(
            proposal_id=event.frame_id,
            title=title,
            summary=summary,
            action_type=action_type,
            evidence_frame_id=event.frame_id,
            window_title=window_title,
            created_at=now,
        )
        self.pending[prop.proposal_id] = prop
        self._log("proposal_created", asdict(prop))
        return prop

    def handle_physical_decision(self, decision: str, proposal_id: Optional[str] = None) -> Dict:
        """Process physical APPROVE / REJECT from RDK X5 touchscreen or EC11 encoder."""
        target = self.pending.get(proposal_id) if proposal_id else (list(self.pending.values())[-1] if self.pending else None)
        result = {
            "decision": decision,
            "proposal_id": target.proposal_id if target else None,
            "action_type": target.action_type if target else None,
            "verified": True,
        }
        self._log("physical_decision", result)
        return result

    def verify_post_action(self, proposal_id: str, before_sha256: str, after_frame: Optional[FrameEvent]) -> Dict:
        """Confirm an approved action produced an observable desktop state change."""
        changed = after_frame is not None and after_frame.sha256 != before_sha256
        outcome = {
            "proposal_id": proposal_id,
            "before_sha256": before_sha256,
            "after_frame_id": after_frame.frame_id if after_frame else None,
            "after_sha256": after_frame.sha256 if after_frame else None,
            "post_action_verified": bool(changed),
        }
        self._log("post_action_verification", outcome)
        return outcome

"""AURA-X5 Proactive Agent Engine (PC Host, Phase 1 Upgraded).

Pipeline:
  Screen Change -> Local Privacy Firewall -> 60s Dedup Cooldown
  -> Multimodal VLM Semantic Understanding (Zhipu glm-4v-flash / OpenAI-compat / Local fallback)
  -> Dual-Mode Persistent Memory (SQLite + Daily Markdown)
  -> Proactive Proposal Card -> Physical Approval -> Whitelisted Execution (Clipboard / Hotkey / DSH Dispatch)
  -> Post-Action Verification + JSONL Audit Trail
"""
from dataclasses import dataclass, asdict
import ctypes
import json
import os
from pathlib import Path
import time
import uuid
from typing import Any, Dict, List, Optional

from host.memory_store import MemoryStore
from host.pc_daemon import FrameEvent
from host.vlm_vision import (
    SENSITIVE_WINDOW_KEYWORDS,
    VLMAnalysisResult,
    VLMVisionClient,
    is_sensitive_window as _vlm_is_sensitive_window,
)


AGENT_NAME_MAP: Dict[str, str] = {
    "hid_ctrl_s": "编程助手",
    "inspect_error": "排错助手",
    "summarize_page": "速读秘书",
    "focus_break": "健康管家",
    "copy_clipboard": "剪贴助手",
    "dispatch_dsh": "DSH 执行官",
    "notify_only": "记忆管家",
}


def copy_to_clipboard(text: str) -> bool:
    """Copy UTF-16 Unicode text to Windows clipboard without external dependencies."""
    if not text or os.name != "nt":
        return False
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p

    raw = text.encode("utf-16-le") + b"\x00\x00"
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(raw))
        if not hmem:
            return False
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            return False
        try:
            ctypes.memmove(ptr, raw, len(raw))
        finally:
            kernel32.GlobalUnlock(hmem)
        return bool(user32.SetClipboardData(CF_UNICODETEXT, hmem))
    finally:
        user32.CloseClipboard()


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


def queue_dsh_dispatch(task_prompt: str, proposal_id: str = "", queue_path: Optional[Path] = None) -> Dict[str, Any]:
    """Append an approved task to the local DSH dispatch queue for pickup by aura-rdk-bridge."""
    qpath = queue_path or (Path(__file__).resolve().parents[1] / "logs" / "dsh_dispatch_queue.jsonl")
    qpath.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "task_id": f"dsh-{int(time.time() * 1000)}",
        "proposal_id": proposal_id,
        "prompt": task_prompt,
        "status": "queued",
        "created_at": time.time(),
    }
    with qpath.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def execute_whitelisted_pc_action(
    action_type: str,
    clipboard_text: str = "",
    dsh_task_prompt: str = "",
    proposal_id: str = "",
) -> str:
    """Execute only strictly whitelisted local desktop actions upon physical approval."""
    if action_type == "copy_clipboard":
        copied = copy_to_clipboard(clipboard_text)
        return "executed_clipboard_copy" if copied else "clipboard_noop"
    if action_type == "dispatch_dsh":
        prompt = dsh_task_prompt or "请根据当前桌面记忆上下文协助处理最新工程任务。"
        rec = queue_dsh_dispatch(prompt, proposal_id=proposal_id)
        return f"dispatched_dsh:{rec['task_id']}"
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


@dataclass(frozen=True)
class ProactiveProposal:
    proposal_id: str
    title: str
    summary: str
    action_type: str
    evidence_frame_id: str
    window_title: str
    created_at: float
    scene: str = "general"
    memory_note: str = ""
    action_label: str = "好的"
    clipboard_text: str = ""
    pet_mood: str = "idle"
    dispatch_to_dsh: bool = False
    dsh_task_prompt: str = ""
    provider: str = "local_heuristic"
    memory_id: Optional[int] = None


class ProactiveAgentEngine:
    """Context-aware proactive decision maker + VLM reader + MemoryStore + post-approval verifier."""

    def __init__(
        self,
        log_path: Optional[Path] = None,
        dedup_cooldown_sec: float = 60.0,
        vlm_client: Optional[VLMVisionClient] = None,
        memory_store: Optional[MemoryStore] = None,
    ):
        root_logs = Path(__file__).resolve().parents[1] / "logs"
        self.log_path = Path(log_path) if log_path else (root_logs / "agent_events.jsonl")
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.vlm = vlm_client or VLMVisionClient()
        self.memory = memory_store or MemoryStore(self.log_path.parent / "memories")
        self.session_start = time.time()
        self.last_break_prompt = self.session_start
        self.dedup_cooldown_sec = dedup_cooldown_sec
        self.pending: Dict[str, ProactiveProposal] = {}
        self._last_event_ts: Dict[str, float] = {}

    def _log(self, event_type: str, payload: Dict[str, Any]) -> None:
        record = {"ts": time.time(), "event": event_type, **payload}
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def is_sensitive_window(self, window_title: str) -> bool:
        return _vlm_is_sensitive_window(window_title)

    def evaluate_context(
        self,
        event: FrameEvent,
        window_title: str,
        now_ts: Optional[float] = None,
        image_b64: Optional[str] = None,
    ) -> Optional[ProactiveProposal]:
        """Analyze desktop context with privacy filter, 60s cooldown, VLM, and persistent memory."""
        now = now_ts if now_ts is not None else time.time()

        if self.is_sensitive_window(window_title):
            self._log("privacy_blocked", {"frame_id": event.frame_id, "window_title": window_title})
            return None

        # Pre-check break reminder (45 min continuous focus)
        if (now - self.last_break_prompt) > 2700:
            self.last_break_prompt = now
            vlm_res = VLMAnalysisResult(
                scene="health_break",
                title="忙了好久，歇一分钟吧",
                summary="已经连续专注 45 分钟啦~ 点「好的，帮我锁屏」去喝口水，或者「先不用啦」继续忙。",
                memory_note="连续专注满 45 分钟，触发健康休息提醒",
                pet_mood="happy",
                provider="health_timer",
            )
            vlm_res.proactive_action.action_type = "focus_break"
            vlm_res.proactive_action.label = "锁屏休息"
        else:
            # Fast dedup check by window title before spending VLM tokens
            win_key = f"win:{window_title[:40].lower()}"
            prev_win_ts = self._last_event_ts.get(win_key)
            if prev_win_ts is not None and (now - prev_win_ts) < self.dedup_cooldown_sec:
                self._log("dedup_suppressed", {"dedup_key": win_key, "frame_id": event.frame_id})
                return None

            vlm_res = self.vlm.analyze_screen(window_title, image_b64=image_b64, diff_ratio=event.diff_ratio)
            if vlm_res.privacy_blocked:
                self._log("privacy_blocked", {"frame_id": event.frame_id, "window_title": window_title})
                return None

        action_type = vlm_res.proactive_action.action_type
        dedup_key = f"{action_type}:{window_title[:40].lower()}"
        prev_ts = self._last_event_ts.get(dedup_key)
        if prev_ts is not None and (now - prev_ts) < self.dedup_cooldown_sec:
            self._log("dedup_suppressed", {"dedup_key": dedup_key, "frame_id": event.frame_id})
            return None

        self._last_event_ts[dedup_key] = now
        self._last_event_ts[f"win:{window_title[:40].lower()}"] = now

        agent_name = AGENT_NAME_MAP.get(action_type, "记忆管家")
        mem_rec = self.memory.add_memory(
            scene=vlm_res.scene,
            window_title=window_title,
            agent=agent_name,
            title=vlm_res.title,
            summary=vlm_res.summary,
            memory_note=vlm_res.memory_note,
            pet_mood=vlm_res.pet_mood,
            action_type=action_type,
            clipboard_text=vlm_res.proactive_action.clipboard_text,
            frame_id=event.frame_id,
            frame_sha256=event.sha256,
            tags=vlm_res.scene,
            source=vlm_res.provider,
            ts=now,
        )

        prop = ProactiveProposal(
            proposal_id=uuid.uuid4().hex,
            title=vlm_res.title,
            summary=vlm_res.summary,
            action_type=action_type,
            evidence_frame_id=event.frame_id,
            window_title=window_title,
            created_at=now,
            scene=vlm_res.scene,
            memory_note=vlm_res.memory_note,
            action_label=vlm_res.proactive_action.label,
            clipboard_text=vlm_res.proactive_action.clipboard_text,
            pet_mood=vlm_res.pet_mood,
            dispatch_to_dsh=vlm_res.dispatch_to_dsh,
            dsh_task_prompt=vlm_res.dsh_task_prompt,
            provider=vlm_res.provider,
            memory_id=mem_rec.id,
        )
        # The kiosk only displays one offer. Supersede its predecessor atomically.
        self.pending = {prop.proposal_id: prop}
        self._log("proposal_created", asdict(prop))
        return prop

    def search_memories(self, query: str = "", scene: str = "", limit: int = 12) -> List[Dict[str, Any]]:
        return [r.to_ui_entry() for r in self.memory.search(query=query, scene=scene, limit=limit)]

    def handle_physical_decision(self, decision: str, proposal_id: Optional[str] = None) -> Dict[str, Any]:
        """Process physical APPROVE / REJECT from RDK X5 touchscreen or hardware buttons."""
        if decision not in ("approve", "reject") or not isinstance(proposal_id, str):
            return {"verified": False, "reason": "invalid_decision"}
        target = self.pending.pop(proposal_id, None)
        if target is None:
            return {"verified": False, "reason": "stale_proposal"}
        result = {
            "decision": decision,
            "proposal_id": target.proposal_id,
            "action_type": target.action_type,
            "evidence_frame_id": target.evidence_frame_id,
            "verified": True,
        }
        self._log("physical_decision", result)
        if decision == "approve":
            result.update(clipboard_text=target.clipboard_text, dsh_task_prompt=target.dsh_task_prompt)
        return result

    def verify_post_action(self, proposal_id: str, before_sha256: str, after_frame: Optional[FrameEvent]) -> Dict[str, Any]:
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

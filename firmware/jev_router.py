"""AURA-X5 Jev-Style Decision Router (Decisions, not strings).

Runs exclusively on the RDK X5 board to filter high-frequency desktop screen OCR
streams into 4 clean routes with sub-second latency and zero PC compute:

  - DROP          : noise / duplicate / idle screen (zero LLM & zero UI interruption)
  - SENSITIVE     : password / payment / private window (immediate privacy mute)
  - MEMORY_SILENT : valuable project/work/knowledge context -> task tracker & local memory
  - PROACTIVE_NOW : high-value schedule / deadline / stuck error -> 7-inch card + gesture approval

Uses a two-tier decision architecture:
  * Tier-0 (< 2 ms): deterministic privacy, SimHash dedupe, explicit date/time & error signals
  * Tier-1 (< 0.8s): board-side LLM2Jev prefill-only logit softmax via `aura-local-memory` `/decide`
                     (0 decode tokens, reuses mmap'd Qwen2.5-1.5B, optionally pluggable with OpenJev-GGUF)
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import datetime
import hashlib
import json
import os
import re
import threading
import time
from typing import Any, Callable, Optional
import urllib.request


def _local_tz() -> datetime.tzinfo:
    raw_offset = os.environ.get("AURA_TZ_OFFSET_MINUTES", "").strip()
    if raw_offset:
        try:
            mins = int(raw_offset)
            if -720 <= mins <= 840:
                return datetime.timezone(datetime.timedelta(minutes=mins))
        except ValueError:
            pass
    return datetime.datetime.now().astimezone().tzinfo or datetime.timezone(datetime.timedelta(hours=8))


def _parse_explicit_start(text: str, now: datetime.datetime) -> Optional[datetime.datetime]:
    """Conservative local date+time parser (zero hallucination)."""
    dates = re.findall(r"今天|明天|后天|(?:\d{4}[-年/])?\d{1,2}[-月/]\d{1,2}日?", text)
    times = re.findall(r"(?<!\d)(上午|下午|晚上)?\s*(\d{1,2})(?:[:：](\d{2})|[点时](半|\d{1,2})?)(?!\d)", text)
    if len(dates) != 1 or len(times) != 1:
        return None
    date = dates[0]
    period, hour, minutes, part = times[0]
    try:
        offset = {"今天": 0, "明天": 1, "后天": 2}.get(date)
        if offset is not None:
            day = now + datetime.timedelta(days=offset)
        else:
            fields = [int(v) for v in re.findall(r"\d+", date)]
            day = now.replace(
                year=fields[0] if len(fields) == 3 else now.year,
                month=fields[-2],
                day=fields[-1],
            )
        h = int(hour)
        if period in ("下午", "晚上") and 1 <= h < 12:
            h += 12
        if period == "上午" and h > 12:
            return None
        return day.replace(
            hour=h,
            minute=30 if part == "半" else int(minutes or part or 0),
            second=0,
            microsecond=0,
        )
    except ValueError:
        return None

SENSITIVE_PATTERNS = re.compile(
    r"(密码|password|passcode|支付|付款|收银台|网银|银行卡|验证码|短信校验|keepass|1password|bitwarden|微信支付|支付宝|安全中心|私钥|secret\s*key|api[\s_-]*key)",
    re.IGNORECASE,
)

SCHEDULE_KEYWORDS = re.compile(
    r"(会议|评审|答辩|面试|约好|日程|提醒|截止|deadline|提交|汇报|宣讲|排期|开会|出发|航班|高铁|预约|报名截止|周五|周四|周三|周二|周一|周六|周日|明天|后天|下周)",
    re.IGNORECASE,
)

ERROR_PATTERNS = re.compile(
    r"(traceback \(most recent call last\)|error\[e\d+\]|segmentation fault|bus error|modulenotfounderror|typeerror:|attributeerror:|connectionrefusederror|fatal:|exception:|编译失败|报错|超时|timeout|panic:|errno\s+\d+|exit code [1-9])",
    re.IGNORECASE,
)

WORK_SIGNAL_PATTERNS = re.compile(
    r"(github|gitlab|vscode|visual studio|cursor|obsidian|notion|figma|solidworks|cad|prd|文档|设计|方案|实验|代码|commit|pull request|issue|需求|总结|笔记|deepseek|chatgpt|gemini|claude|论文|数据集|训练|benchmark)",
    re.IGNORECASE,
)

NOISE_PROCESSES = {
    "explorer.exe",
    "searchhost.exe",
    "shellexperiencehost.exe",
    "lockapp.exe",
    "dwm.exe",
    "taskmgr.exe",
    "aura-desktop-console.exe",
}

CHOICE_MAP = {
    "A": "NOISE",
    "B": "SCHEDULE_CANDIDATE",
    "C": "TASK_OR_ERROR",
    "D": "MEMORY_WORTHY",
    "E": "URGENT_REPLY",
    "F": "SENSITIVE",
}

DECIDE_SYSTEM_PROMPT = (
    "你是桌面状态分类器。仅输出单个大写字母选项，不要输出其他任何字符。\n"
    "A=无关噪音/空闲界面 B=含明确日期时间的日程或截止提醒 C=代码报错或需要排查的任务 "
    "D=有长期记忆价值的工作笔记或项目进展 E=重要未回复消息 F=密码支付等隐私敏感界面"
)


@dataclass
class DecisionResult:
    choice: str               # NOISE | SCHEDULE_CANDIDATE | TASK_OR_ERROR | MEMORY_WORTHY | URGENT_REPLY | SENSITIVE
    route: str                # DROP | SENSITIVE | MEMORY_SILENT | PROACTIVE_NOW
    score: float              # 0.0 .. 1.0 proactive interruption value
    confidence: float         # 0.0 .. 1.0 classifier confidence
    tier: str                 # tier0_rule | tier1_prefill_logit
    reason: str
    preferred_action: str = ""
    latency_ms: float = 0.0
    fingerprint: str = ""
    probs: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _text_fingerprint(window_title: str, ocr_text: str) -> str:
    norm = re.sub(r"\s+", " ", f"{window_title} {ocr_text[:480]}".strip().lower())
    return hashlib.sha256(norm.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _default_local_decide(prompt: str, system: str, choices: list[str], timeout: float = 10.0) -> Optional[dict[str, Any]]:
    body = json.dumps(
        {"prompt": prompt, "system": system, "choices": choices},
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:18082/decide",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return data if isinstance(data, dict) and data.get("ok") else None


class JevDecisionRouter:
    """Fast Jev-style decision router with dedupe, cooldown, and rejection backoff."""

    def __init__(
        self,
        *,
        decide_fn: Optional[Callable[[str, str, list[str]], Optional[dict[str, Any]]]] = None,
        proactive_threshold: float = 0.75,
        memory_threshold: float = 0.45,
        dedupe_window_s: float = 120.0,
        proactive_cooldown_s: float = 90.0,
        enable_tier1_llm: bool = True,
    ) -> None:
        self._decide_fn = decide_fn or _default_local_decide
        self.proactive_threshold = proactive_threshold
        self.memory_threshold = memory_threshold
        self.dedupe_window_s = dedupe_window_s
        self.proactive_cooldown_s = proactive_cooldown_s
        self.enable_tier1_llm = enable_tier1_llm

        self._lock = threading.RLock()
        self._recent_fps: dict[str, float] = {}
        self._last_proactive_by_key: dict[str, float] = {}
        self._rejection_penalty: dict[str, float] = {}
        self.stats: dict[str, int] = {
            "total": 0,
            "dropped": 0,
            "sensitive": 0,
            "memory_silent": 0,
            "proactive_now": 0,
            "tier1_calls": 0,
        }

    def record_rejection(self, topic_key: str) -> None:
        """Down-weight future proactive popups for a topic the user explicitly rejected."""
        key = str(topic_key or "").strip().lower()[:64]
        if not key:
            return
        with self._lock:
            cur = self._rejection_penalty.get(key, 0.0)
            self._rejection_penalty[key] = min(0.40, round(cur + 0.15, 2))

    def evaluate(
        self,
        *,
        window_title: str,
        process_name: str = "",
        ocr_text: str = "",
        now_dt: Optional[datetime.datetime] = None,
        force: bool = False,
    ) -> DecisionResult:
        t0 = time.perf_counter()
        now_m = time.monotonic()
        now_local = now_dt or datetime.datetime.now(_local_tz())
        w_title = str(window_title or "").strip()[:160]
        p_name = str(process_name or "").strip()[:80]
        text = str(ocr_text or "").strip()[:2000]
        combined = f"{w_title}\n{text}".strip()
        fp = _text_fingerprint(w_title, text)
        topic_key = (p_name or w_title[:24] or "general").lower()

        with self._lock:
            self.stats["total"] += 1
            # Prune expired fingerprints
            self._recent_fps = {k: ts for k, ts in self._recent_fps.items() if (now_m - ts) <= self.dedupe_window_s}

        # 1) Noul Gate #1: Privacy sensitivity (immediate fuse)
        if SENSITIVE_PATTERNS.search(combined):
            return self._finish(
                DecisionResult(
                    choice="SENSITIVE",
                    route="SENSITIVE",
                    score=0.0,
                    confidence=0.98,
                    tier="tier0_rule",
                    reason="检测到密码/支付/隐私敏感上下文，已熔断记录与提案",
                    fingerprint=fp,
                ),
                t0,
            )

        # 2) Noul Gate #2: Empty or system-shell noise
        if (p_name.lower() in NOISE_PROCESSES and not force) or len(combined) < 8:
            return self._finish(
                DecisionResult(
                    choice="NOISE",
                    route="DROP",
                    score=0.05,
                    confidence=0.95,
                    tier="tier0_rule",
                    reason="系统桌面或内容过短，静默忽略",
                    fingerprint=fp,
                ),
                t0,
            )

        # 3) Noul Gate #3: Near-duplicate screen within dedupe window
        if not force:
            with self._lock:
                prev_ts = self._recent_fps.get(fp)
                if prev_ts is not None and (now_m - prev_ts) < self.dedupe_window_s:
                    return self._finish(
                        DecisionResult(
                            choice="NOISE",
                            route="DROP",
                            score=0.10,
                            confidence=0.96,
                            tier="tier0_rule",
                            reason="窗口与文本与近期已处理帧重复，跳过",
                            fingerprint=fp,
                        ),
                        t0,
                    )
                self._recent_fps[fp] = now_m

        # 4) Tier-0 Deterministic High-Precision Signals (< 2 ms)
        det_start = _parse_explicit_start(combined, now_local)
        has_sched_kw = bool(SCHEDULE_KEYWORDS.search(combined))
        has_error = bool(ERROR_PATTERNS.search(combined))
        has_work = bool(WORK_SIGNAL_PATTERNS.search(combined))

        choice = "NOISE"
        confidence = 0.65
        base_score = 0.25
        tier = "tier0_rule"
        reason = "常规浏览内容"
        preferred_action = ""
        probs: dict[str, float] = {}

        if det_start is not None and (has_sched_kw or len(text) >= 10):
            choice = "SCHEDULE_CANDIDATE"
            confidence = 0.92
            base_score = 0.90
            preferred_action = "create_calendar_event"
            reason = f"检测到明确日期时间（{det_start.strftime('%m-%d %H:%M')}），适合一键写入日历"
        elif has_error:
            choice = "TASK_OR_ERROR"
            confidence = 0.86
            base_score = 0.68  # Goes to TaskSessionTracker first; escalates to PROACTIVE_NOW if stuck >= 3x!
            preferred_action = "dispatch_dsh"
            reason = "检测到报错/异常信息，纳入长期任务追踪（反复卡壳时主动召唤板端 DSH）"
        elif has_sched_kw and len(text) >= 16:
            choice = "MEMORY_WORTHY"
            confidence = 0.78
            base_score = 0.62
            reason = "含待办/日程线索但缺少完整日期时间，先沉淀记忆并持续跟踪"
        elif has_work or len(text) >= 80:
            # Ambiguous work/content frame: optionally refine via Tier-1 LLM2Jev prefill logit (< 0.8s)
            choice = "MEMORY_WORTHY" if has_work else "NOISE"
            confidence = 0.72 if has_work else 0.55
            base_score = 0.58 if has_work else 0.30
            reason = "工作/资料上下文，静默沉淀长期记忆" if has_work else "一般文本内容"

            if self.enable_tier1_llm and len(text) >= 24:
                snippet = f"窗口:{w_title[:48]}\n内容:{text[:260]}\n分类:"
                try:
                    with self._lock:
                        self.stats["tier1_calls"] += 1
                    resp = self._decide_fn(snippet, DECIDE_SYSTEM_PROMPT, ["A", "B", "C", "D", "E", "F"])
                    if resp and resp.get("choice") in CHOICE_MAP:
                        lbl = str(resp["choice"])
                        tier = "tier1_prefill_logit"
                        choice = CHOICE_MAP[lbl]
                        confidence = float(resp.get("confidence") or 0.7)
                        probs = dict(resp.get("probs") or {})
                        if choice == "SENSITIVE" and confidence >= 0.65:
                            return self._finish(
                                DecisionResult(
                                    choice="SENSITIVE",
                                    route="SENSITIVE",
                                    score=0.0,
                                    confidence=confidence,
                                    tier=tier,
                                    reason="端侧 Jev 决策模型判定为隐私敏感界面",
                                    fingerprint=fp,
                                    probs=probs,
                                ),
                                t0,
                            )
                        score_by_choice = {
                            "NOISE": 0.15,
                            "MEMORY_WORTHY": 0.58,
                            "TASK_OR_ERROR": 0.66,
                            "URGENT_REPLY": 0.76,
                            "SCHEDULE_CANDIDATE": 0.84,
                        }
                        base_score = round(score_by_choice.get(choice, 0.35) * (0.6 + 0.4 * confidence), 3)
                        if choice == "SCHEDULE_CANDIDATE":
                            preferred_action = "create_calendar_event"
                            reason = "端侧 Jev 决策判定为日程安排"
                        elif choice == "TASK_OR_ERROR":
                            preferred_action = "dispatch_dsh"
                            reason = "端侧 Jev 决策判定为待处理任务/问题"
                        elif choice == "URGENT_REPLY":
                            preferred_action = "copy_clipboard"
                            reason = "端侧 Jev 决策判定为重要消息待回复"
                        elif choice == "MEMORY_WORTHY":
                            reason = "端侧 Jev 决策判定为高价值长期记忆"
                        else:
                            reason = "端侧 Jev 决策判定为无关噪音"
                except Exception:
                    # Keep fast Tier-0 decision cleanly without blocking the pipeline
                    pass

        # 5) Apply rejection backoff & per-topic proactive cooldown
        with self._lock:
            penalty = self._rejection_penalty.get(topic_key, 0.0)
            last_prop_ts = self._last_proactive_by_key.get(topic_key, 0.0)
        final_score = max(0.0, min(1.0, round(base_score - penalty, 3)))

        in_cooldown = (not force) and last_prop_ts > 0 and (now_m - last_prop_ts) < self.proactive_cooldown_s
        if final_score >= self.proactive_threshold and not in_cooldown:
            route = "PROACTIVE_NOW"
            with self._lock:
                self._last_proactive_by_key[topic_key] = now_m
        elif final_score >= self.memory_threshold:
            route = "MEMORY_SILENT"
        else:
            route = "DROP"

        return self._finish(
            DecisionResult(
                choice=choice,
                route=route,
                score=final_score,
                confidence=round(confidence, 3),
                tier=tier,
                reason=reason,
                preferred_action=preferred_action,
                fingerprint=fp,
                probs=probs,
            ),
            t0,
        )

    def _finish(self, res: DecisionResult, t0: float) -> DecisionResult:
        res.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        with self._lock:
            if res.route == "DROP":
                self.stats["dropped"] += 1
            elif res.route == "SENSITIVE":
                self.stats["sensitive"] += 1
            elif res.route == "MEMORY_SILENT":
                self.stats["memory_silent"] += 1
            elif res.route == "PROACTIVE_NOW":
                self.stats["proactive_now"] += 1
        return res

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "proactive_threshold": self.proactive_threshold,
                "memory_threshold": self.memory_threshold,
                "dedupe_window_s": self.dedupe_window_s,
                "proactive_cooldown_s": self.proactive_cooldown_s,
                "enable_tier1_llm": self.enable_tier1_llm,
                "stats": dict(self.stats),
            }

"""AURA-X5 RDK X5 Zero-Cost Local Screen OCR + Daily Observation & Review Engine.

Runs 100% locally on RDK X5 (zero cloud API cost, full privacy):
  1. Extracts Chinese/English text from incoming desktop frames via offline `rapidocr-onnxruntime`.
  2. Persists structured daily observations into `/opt/aura_x5/logs/daily_observations_YYYY-MM-DD.jsonl`
     to build AURA's own proprietary personal timeline & reflection data barrier.
  3. Produces structured daily reviews (focus breakdown, key OCR highlights, extracted action cues)
     usable directly on the 7-inch screen and `apps/desktop-console`.
"""
from collections import Counter
from dataclasses import dataclass, asdict
import json
from pathlib import Path
import threading
import time
if __package__:
    from . import runtime_samples
else:
    import runtime_samples
from typing import Any, Dict, List, Optional
import numpy as np


@dataclass
class ScreenObservation:
    ts: float
    time_str: str
    window_title: str
    ocr_lines: List[str]
    ocr_ms: float
    summary: str
    category: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def classify_observation(window_title: str, ocr_text: str) -> str:
    blob = f"{window_title} {ocr_text}".lower()
    if any(k in blob for k in ("traceback", "error", "exception", "failed", "报错", "异常")):
        return "排错调试"
    if any(k in blob for k in ("code", "py", "tsx", "rust", "git", "github", "vscode", "terminal", "powershell")):
        return "编码开发"
    if any(k in blob for k in ("日历", "日程", "截止", "deadline", "报名", "会议", "安排")):
        return "日程规划"
    if any(k in blob for k in ("pdf", "论文", "文档", "prd", "obsidian", "notion", "md")):
        return "资料研读"
    if any(k in blob for k in ("kicad", "solidworks", "cad", "bambu", "3d", "stl")):
        return "硬件与结构"
    return "日常办公"


class EdgeOCRReviewer:
    """Offline RapidOCR screen reader + local daily journal & self-review generator."""

    def __init__(self, log_dir: Optional[Path] = None, enable_ocr: bool = True):
        self.log_dir = Path(log_dir) if log_dir else (Path(__file__).resolve().parents[1] / "logs" / "edge_observations")
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self._ocr = None
        self._ocr_lock = threading.Lock()
        self.ocr_ready = False
        if enable_ocr:
            try:
                from rapidocr_onnxruntime import RapidOCR  # type: ignore

                # Cap ONNX threads to 2 so background OCR never starves local LLM / voice ASR.
                try:
                    self._ocr = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
                except TypeError:
                    self._ocr = RapidOCR()
                self.ocr_ready = True
            except Exception:
                self._ocr = None
                self.ocr_ready = False

    def _today_file(self, date_str: Optional[str] = None) -> Path:
        day = date_str or time.strftime("%Y-%m-%d")
        return self.log_dir / f"daily_observations_{day}.jsonl"

    def extract_text_lines(self, rgb_hwc: np.ndarray, max_lines: int = 8) -> tuple[List[str], float]:
        if self._ocr is None:
            return [], 0.0
        t0 = time.perf_counter()
        with self._ocr_lock:
            result, _ = self._ocr(rgb_hwc)
        ms = round((time.perf_counter() - t0) * 1000.0, 1)
        lines: List[str] = []
        if result:
            for item in result:
                if len(item) >= 2 and isinstance(item[1], str):
                    txt = item[1].strip()
                    if len(txt) >= 2 and txt not in lines:
                        lines.append(txt[:80])
                        if len(lines) >= max_lines:
                            break
        # Only expose line lengths and a masked initial, even for paired requests.
        masked = " · ".join((s[0] if len(s) > 3 and "\u4e00" <= s[0] <= "\u9fff" else "") + "•••" for s in lines[:2])
        runtime_samples.record("ocr", ms, lines=len(lines), preview=masked)
        return lines, ms

    def record_frame(self, window_title: str, rgb_hwc: Optional[np.ndarray] = None, fallback_summary: str = "") -> ScreenObservation:
        lines, ocr_ms = self.extract_text_lines(rgb_hwc) if rgb_hwc is not None else ([], 0.0)
        joined = " · ".join(lines[:4])
        category = classify_observation(window_title, joined)
        summary = joined[:110] if joined else (fallback_summary or f"正在「{window_title[:24]}」专注工作")
        obs = ScreenObservation(
            ts=time.time(),
            time_str=time.strftime("%H:%M"),
            window_title=window_title or "Desktop",
            ocr_lines=lines,
            ocr_ms=ocr_ms,
            summary=summary,
            category=category,
        )
        with self._today_file().open("a", encoding="utf-8") as f:
            f.write(json.dumps(obs.to_dict(), ensure_ascii=False) + "\n")
        return obs

    def load_observations(self, date_str: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        path = self._today_file(date_str)
        if not path.exists():
            return []
        rows: List[Dict[str, Any]] = []
        for ln in path.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            try:
                rows.append(json.loads(ln))
            except json.JSONDecodeError:
                continue
        return rows[-limit:]

    def build_daily_review(self, date_str: Optional[str] = None) -> Dict[str, Any]:
        day = date_str or time.strftime("%Y-%m-%d")
        obs = self.load_observations(day, limit=200)
        if not obs:
            return {
                "date": day,
                "total_observations": 0,
                "top_categories": [],
                "highlights": [],
                "review_text": f"{day} 暂无本地观察记录，保持桌面观察开启后会自动沉淀复盘。",
            }

        cat_counts = Counter(o.get("category", "日常办公") for o in obs)
        top_cats = [{"category": k, "count": v} for k, v in cat_counts.most_common(5)]
        highlights = []
        seen = set()
        for o in reversed(obs):
            s = str(o.get("summary") or "").strip()
            if s and s not in seen:
                seen.add(s)
                highlights.append(f"[{o.get('time_str', '')}] ({o.get('category', '')}) {s[:72]}")
                if len(highlights) >= 6:
                    break

        top_desc = "、".join(f"{c['category']}({c['count']}次)" for c in top_cats[:3])
        review_text = (
            f"今日（{day}）本地共沉淀 {len(obs)} 条屏幕观察（0 云端费用）。"
            f"主要精力分布：{top_desc}。最新焦点：{highlights[0] if highlights else '无'}。"
        )
        return {
            "date": day,
            "total_observations": len(obs),
            "top_categories": top_cats,
            "highlights": highlights,
            "review_text": review_text,
        }

"""Lightweight PC desktop screen preview processor + 8s live OCR->Jev fast-track for RDK X5.

Accepts compressed WebP/PNG/JPEG base64 snapshots from the paired Windows desktop
console (`POST /api/host/preview`), respects privacy shield & kill-switch state,
produces a crisp <=960px JPEG base64 frame for `projection.js`, and runs a
throttled non-blocking RapidOCR -> Jev -> TaskTracker -> ProactiveEngine fast-track
so live desktop changes trigger 7-inch proposals within ~5-8 seconds instead of
waiting behind historical PC capture backlogs.
"""

from __future__ import annotations

import base64
import hashlib
import io
import threading
import time
from typing import Any, Callable, Optional
import numpy as np
from PIL import Image

MAX_DECODED_BYTES = 3 * 1024 * 1024
MAX_WIDTH = 960
JPEG_QUALITY = 76


def transcode_preview_to_jpeg_b64(payload: dict[str, Any]) -> tuple[str, Optional[Image.Image]]:
    """Decode `preview_b64` / `preview_webp_b64` / `preview_png_b64` into <=960px JPEG base64."""
    raw_b64 = (
        payload.get("preview_b64")
        or payload.get("preview_webp_b64")
        or payload.get("preview_png_b64")
        or ""
    )
    if not isinstance(raw_b64, str) or not raw_b64.strip():
        return "", None
    raw = base64.b64decode(raw_b64.strip(), validate=False)
    if not raw or len(raw) > MAX_DECODED_BYTES:
        raise ValueError("preview image size out of bounds")

    img = Image.open(io.BytesIO(raw)).convert("RGB")
    if img.width > MAX_WIDTH:
        new_h = max(32, int(round(img.height * (MAX_WIDTH / float(img.width)))))
        img = img.resize((MAX_WIDTH, new_h), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii"), img


def apply_host_preview(
    state_dict: dict[str, Any],
    payload: dict[str, Any],
    *,
    kill_latched: bool = False,
) -> tuple[dict[str, Any], Optional[Image.Image]]:
    """Update shared board `state_dict` with incoming desktop projection frame safely."""
    privacy = bool(payload.get("privacy_shield", False)) or bool(state_dict.get("privacy_shield", False))
    state_dict["connected_pc"] = True
    if payload.get("window_title"):
        state_dict["window_title"] = str(payload["window_title"])[:160]

    if kill_latched or privacy:
        state_dict["preview_b64"] = None
        if privacy:
            state_dict["window_title"] = "隐私保护中"
        return {"ok": True, "streaming": False, "privacy": privacy}, None

    jpeg_b64, rgb_img = transcode_preview_to_jpeg_b64(payload)
    if jpeg_b64:
        state_dict["preview_b64"] = jpeg_b64
        return {"ok": True, "streaming": True, "bytes": len(jpeg_b64)}, rgb_img
    return {"ok": True, "streaming": bool(state_dict.get("preview_b64"))}, None


class LivePreviewFastTrack:
    """Throttled non-blocking board-side OCR -> Jev -> Proactive fast-track on live preview frames."""

    def __init__(
        self,
        *,
        ocr_reviewer: Any,
        on_ingest: Callable[[str, str, str], dict[str, Any]],
        set_analyzing: Optional[Callable[..., None]] = None,
        min_interval_s: float = 8.0,
    ) -> None:
        self._ocr = ocr_reviewer
        self._on_ingest = on_ingest
        self._set_analyzing = set_analyzing
        self.min_interval_s = float(min_interval_s)
        self._lock = threading.Lock()
        self._busy = False
        self._last_ts = 0.0
        self._last_hash = ""
        self.stats = {"runs": 0, "skipped_busy": 0, "skipped_interval": 0, "skipped_dup": 0, "errors": 0}

    def maybe_schedule(
        self,
        *,
        window_title: str,
        process_name: str,
        rgb_img: Optional[Image.Image],
        jpeg_b64: str,
    ) -> bool:
        if rgb_img is None or not jpeg_b64 or not getattr(self._ocr, "ocr_ready", False):
            return False
        now = time.monotonic()
        fp = hashlib.sha256(jpeg_b64[:4096].encode("ascii", errors="ignore")).hexdigest()[:16]
        with self._lock:
            if self._busy:
                self.stats["skipped_busy"] += 1
                return False
            if fp == self._last_hash:
                self.stats["skipped_dup"] += 1
                return False
            if (now - self._last_ts) < self.min_interval_s:
                self.stats["skipped_interval"] += 1
                return False
            self._busy = True
            self._last_ts = now
            self._last_hash = fp

        img_copy = rgb_img.copy()

        def _worker() -> None:
            try:
                if self._set_analyzing:
                    self._set_analyzing(True, stage="ocr", label="正在实时识别当前屏幕…", snippet=window_title[:36] or "端侧离线 OCR")
                rgb_arr = np.asarray(img_copy, dtype=np.uint8)
                lines, ocr_ms = self._ocr.extract_text_lines(rgb_arr, max_lines=18)
                text = "\n".join(lines).strip()
                with self._lock:
                    self.stats["runs"] += 1
                if text:
                    res = self._on_ingest(window_title, process_name, text)
                    dec = res.get("decision") or {}
                    snippet = str((res.get("proposal") or {}).get("title") or dec.get("reason") or f"OCR {ocr_ms:.0f}ms")
                    if self._set_analyzing:
                        self._set_analyzing(False, stage="ocr", snippet=snippet[:48], hold_s=3.5, inc_count=True)
                elif self._set_analyzing:
                    self._set_analyzing(False, stage="ocr", snippet="当前画面无新增文字", hold_s=2.0)
            except Exception:
                with self._lock:
                    self.stats["errors"] += 1
                if self._set_analyzing:
                    self._set_analyzing(False, stage="ocr", hold_s=1.0)
            finally:
                with self._lock:
                    self._busy = False

        threading.Thread(target=_worker, name="live-preview-ocr", daemon=True).start()
        return True

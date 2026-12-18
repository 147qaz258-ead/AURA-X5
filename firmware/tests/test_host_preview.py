"""Unit tests for host_preview.py and LivePreviewFastTrack (8s live OCR->Jev fast-track)."""

from __future__ import annotations

import base64
import io
import sys
import threading
import time
import unittest
from pathlib import Path

from PIL import Image

FIRMWARE_DIR = Path(__file__).resolve().parents[1]
if str(FIRMWARE_DIR) not in sys.path:
    sys.path.insert(0, str(FIRMWARE_DIR))

from host_preview import (  # noqa: E402
    LivePreviewFastTrack,
    MAX_WIDTH,
    apply_host_preview,
    transcode_preview_to_jpeg_b64,
)


def _make_png_b64(width: int = 1280, height: int = 720, color: tuple[int, int, int] = (24, 36, 56)) -> str:
    img = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


class FakeOCR:
    def __init__(self, lines: list[str], delay_s: float = 0.0, fail: bool = False) -> None:
        self.ocr_ready = True
        self._lines = lines
        self._delay_s = delay_s
        self._fail = fail
        self.calls = 0

    def extract_text_lines(self, rgb_arr, max_lines: int = 18):
        self.calls += 1
        if self._delay_s > 0:
            time.sleep(self._delay_s)
        if self._fail:
            raise RuntimeError("synthetic ocr failure")
        return self._lines[:max_lines], 42.5


class HostPreviewTests(unittest.TestCase):
    def test_transcode_scales_down_to_max_width(self) -> None:
        b64, img = transcode_preview_to_jpeg_b64({"preview_png_b64": _make_png_b64(1920, 1080)})
        self.assertTrue(b64)
        self.assertIsNotNone(img)
        assert img is not None
        self.assertEqual(img.width, MAX_WIDTH)
        self.assertEqual(img.height, 540)

    def test_apply_host_preview_respects_privacy_and_kill_switch(self) -> None:
        state: dict = {"privacy_shield": False}
        res, img = apply_host_preview(
            state,
            {"window_title": "VS Code", "preview_png_b64": _make_png_b64(800, 450)},
        )
        self.assertTrue(res["streaming"])
        self.assertIsNotNone(img)
        self.assertEqual(state["window_title"], "VS Code")
        self.assertTrue(state["preview_b64"])

        res_priv, img_priv = apply_host_preview(
            state,
            {"window_title": "Bitwarden", "privacy_shield": True, "preview_png_b64": _make_png_b64(800, 450)},
        )
        self.assertFalse(res_priv["streaming"])
        self.assertIsNone(img_priv)
        self.assertIsNone(state["preview_b64"])
        self.assertEqual(state["window_title"], "隐私保护中")

        res_kill, img_kill = apply_host_preview(
            state,
            {"window_title": "Chrome", "preview_png_b64": _make_png_b64(800, 450)},
            kill_latched=True,
        )
        self.assertFalse(res_kill["streaming"])
        self.assertIsNone(img_kill)

    def test_fast_track_runs_ocr_ingest_dedupe_and_interval(self) -> None:
        done = threading.Event()
        ingested: list[tuple[str, str, str]] = []
        analyzing_events: list[tuple[bool, str]] = []

        def on_ingest(wt: str, pn: str, text: str) -> dict:
            ingested.append((wt, pn, text))
            done.set()
            return {"proposal": {"title": "明天 15:00 项目评审"}}

        def set_analyzing(active: bool, **kwargs) -> None:
            analyzing_events.append((active, str(kwargs.get("snippet") or "")))

        ocr = FakeOCR(["明天下午3点项目评审", "地点 会议室A"])
        ft = LivePreviewFastTrack(
            ocr_reviewer=ocr,
            on_ingest=on_ingest,
            set_analyzing=set_analyzing,
            min_interval_s=8.0,
        )

        state: dict = {}
        _, rgb1 = apply_host_preview(state, {"preview_png_b64": _make_png_b64(640, 360, (10, 20, 30))})
        jpeg1 = state["preview_b64"]
        scheduled = ft.maybe_schedule(
            window_title="WeChat",
            process_name="WeChat.exe",
            rgb_img=rgb1,
            jpeg_b64=jpeg1,
        )
        self.assertTrue(scheduled)
        self.assertTrue(done.wait(timeout=3.0))
        time.sleep(0.05)

        self.assertEqual(ft.stats["runs"], 1)
        self.assertEqual(len(ingested), 1)
        self.assertIn("明天下午3点项目评审", ingested[0][2])
        self.assertEqual(analyzing_events[0][0], True)
        self.assertEqual(analyzing_events[-1][0], False)
        self.assertIn("项目评审", analyzing_events[-1][1])

        # Identical frame should be skipped as duplicate
        self.assertFalse(
            ft.maybe_schedule(window_title="WeChat", process_name="WeChat.exe", rgb_img=rgb1, jpeg_b64=jpeg1)
        )
        self.assertEqual(ft.stats["skipped_dup"], 1)

        # Different frame within min_interval_s should be skipped by throttle
        state2: dict = {}
        _, rgb2 = apply_host_preview(state2, {"preview_png_b64": _make_png_b64(640, 360, (200, 120, 40))})
        self.assertFalse(
            ft.maybe_schedule(
                window_title="Chrome",
                process_name="chrome.exe",
                rgb_img=rgb2,
                jpeg_b64=state2["preview_b64"],
            )
        )
        self.assertEqual(ft.stats["skipped_interval"], 1)

    def test_fast_track_recovers_cleanly_after_ocr_error(self) -> None:
        ocr = FakeOCR([], fail=True)
        flags: list[bool] = []
        ft = LivePreviewFastTrack(
            ocr_reviewer=ocr,
            on_ingest=lambda *_: {},
            set_analyzing=lambda active, **_: flags.append(active),
            min_interval_s=0.0,
        )
        state: dict = {}
        _, rgb = apply_host_preview(state, {"preview_png_b64": _make_png_b64(320, 180, (99, 88, 77))})
        self.assertTrue(
            ft.maybe_schedule(window_title="Err", process_name="err.exe", rgb_img=rgb, jpeg_b64=state["preview_b64"])
        )
        deadline = time.monotonic() + 2.0
        while ft.stats["errors"] == 0 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(ft.stats["errors"], 1)
        self.assertEqual(flags, [True, False])


if __name__ == "__main__":
    unittest.main()

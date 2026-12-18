"""Unit tests for JevDecisionRouter and TaskSessionTracker (AURA-X5 M1 core loop)."""

from __future__ import annotations

import datetime
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from jev_router import JevDecisionRouter
from task_tracker import TaskSessionTracker


class JevRouterAndTaskTrackerTests(unittest.TestCase):
    def test_tier0_routes_sensitive_noise_schedule_and_dedupe(self) -> None:
        calls: list[str] = []

        def fake_decide(prompt: str, system: str, choices: list[str]):
            calls.append(prompt)
            return {"ok": True, "choice": "D", "confidence": 0.88, "probs": {"D": 0.88, "A": 0.12}}

        router = JevDecisionRouter(decide_fn=fake_decide, proactive_cooldown_s=60.0)
        now = datetime.datetime(2026, 12, 15, 10, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=8)))

        # 1) Privacy sensitive -> SENSITIVE immediately (0 LLM calls)
        r_priv = router.evaluate(window_title="支付宝收银台", process_name="chrome.exe", ocr_text="请输入支付密码确认付款", now_dt=now)
        self.assertEqual(r_priv.route, "SENSITIVE")
        self.assertEqual(r_priv.choice, "SENSITIVE")
        self.assertEqual(len(calls), 0)

        # 2) System shell noise -> DROP
        r_noise = router.evaluate(window_title="桌面", process_name="explorer.exe", ocr_text="回收站", now_dt=now)
        self.assertEqual(r_noise.route, "DROP")

        # 3) Explicit schedule date+time -> PROACTIVE_NOW (Tier-0 instant!)
        r_sched = router.evaluate(
            window_title="微信 - 项目组群",
            process_name="WeChat.exe",
            ocr_text="提醒大家，明天下午3点准时进行 AURA-X5 联调评审会议。",
            now_dt=now,
        )
        self.assertEqual(r_sched.choice, "SCHEDULE_CANDIDATE")
        self.assertEqual(r_sched.route, "PROACTIVE_NOW")
        self.assertEqual(r_sched.preferred_action, "create_calendar_event")
        self.assertGreaterEqual(r_sched.score, 0.75)

        # 4) Exact duplicate frame -> DROP
        r_dup = router.evaluate(
            window_title="微信 - 项目组群",
            process_name="WeChat.exe",
            ocr_text="提醒大家，明天下午3点准时进行 AURA-X5 联调评审会议。",
            now_dt=now,
        )
        self.assertEqual(r_dup.route, "DROP")

        # 5) Ambiguous work note -> calls Tier-1 prefill logit decide -> MEMORY_SILENT
        r_work = router.evaluate(
            window_title="AURA 架构设计笔记 - Obsidian",
            process_name="Obsidian.exe",
            ocr_text="今天验证了 50Hz 余弦缓入缓出曲线，舵机运动流畅度提升明显，下一步继续完善多源连接器。",
            now_dt=now,
        )
        self.assertEqual(r_work.tier, "tier1_prefill_logit")
        self.assertEqual(r_work.choice, "MEMORY_WORTHY")
        self.assertEqual(r_work.route, "MEMORY_SILENT")
        self.assertEqual(len(calls), 1)

    def test_rejection_backoff_reduces_score(self) -> None:
        router = JevDecisionRouter(enable_tier1_llm=False, proactive_cooldown_s=0.0)
        now = datetime.datetime(2026, 12, 15, 10, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=8)))
        router.record_rejection("wechat.exe")
        router.record_rejection("wechat.exe")
        res = router.evaluate(
            window_title="微信",
            process_name="WeChat.exe",
            ocr_text="明天下午4点同步一下进度",
            now_dt=now,
        )
        # Base 0.90 - 0.30 penalty = 0.60 -> demoted to MEMORY_SILENT instead of nagging popup!
        self.assertLess(res.score, 0.75)
        self.assertEqual(res.route, "MEMORY_SILENT")

    def test_task_tracker_periodic_rollup_and_stuck_error_escalation(self) -> None:
        rollups: list[tuple[str, str, str]] = []

        def on_rollup(title: str, body: str, src: str) -> str:
            rollups.append((title, body, src))
            return f"已提炼：{title}"

        with tempfile.TemporaryDirectory() as td:
            tracker = TaskSessionTracker(
                store_path=Path(td) / "sessions.json",
                rollup_interval_s=600.0,
                min_obs_for_rollup=3,
                stuck_window_s=180.0,
                stuck_threshold=3,
                on_rollup=on_rollup,
            )
            t0 = 1_700_000_000.0
            r1 = tracker.record(
                window_title="aura_x5 - Visual Studio Code",
                process_name="Code.exe",
                ocr_text="ModuleNotFoundError: No module named 'rapidocr_onnxruntime' at line 12",
                choice="TASK_OR_ERROR",
                now_ts=t0,
            )
            self.assertIsNone(r1["stuck_escalation"])

            r2 = tracker.record(
                window_title="aura_x5 - Visual Studio Code",
                process_name="Code.exe",
                ocr_text="ModuleNotFoundError: No module named 'rapidocr_onnxruntime' retry",
                choice="TASK_OR_ERROR",
                now_ts=t0 + 40,
            )
            self.assertIsNone(r2["stuck_escalation"])

            # 3rd hit within 180s -> triggers stuck_escalation!
            r3 = tracker.record(
                window_title="aura_x5 - Visual Studio Code",
                process_name="Code.exe",
                ocr_text="ModuleNotFoundError: No module named 'rapidocr_onnxruntime' still failing",
                choice="TASK_OR_ERROR",
                now_ts=t0 + 90,
            )
            self.assertIsNotNone(r3["stuck_escalation"])
            self.assertEqual(r3["stuck_escalation"]["hits"], 3)
            self.assertIn("ModuleNotFoundError", r3["stuck_escalation"]["prompt"])

            # 4th observation after rollup_interval_s -> triggers periodic silent memory rollup!
            r4 = tracker.record(
                window_title="aura_x5 - Visual Studio Code",
                process_name="Code.exe",
                ocr_text="已安装缺失依赖并跑通全部单元测试",
                choice="MEMORY_WORTHY",
                now_ts=t0 + 650,
            )
            self.assertEqual(len(rollups), 1)
            self.assertIn("阶段工作复盘", r4["rollup_memory"])
            self.assertIn("aura_x5", tracker.build_dsh_context(now_ts=t0 + 660))


if __name__ == "__main__":
    unittest.main()

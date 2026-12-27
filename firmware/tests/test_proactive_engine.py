import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from proactive_engine import ProactiveEngine, explicit_start, CST  # noqa: E402
from datetime import datetime


class ProactiveEngineTests(unittest.TestCase):
    def test_zero_hardcoding_fails_fast_without_central_analyzer_and_respects_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. No central analyzer bound -> fails fast instead of fabricating heuristic proposals
            engine_unbound = ProactiveEngine(store_path=Path(tmp) / "unbound.json")
            res_unbound = engine_unbound.observe("VS Code", text_excerpt="随便一段文字")
            self.assertFalse(res_unbound["ok"])
            self.assertTrue(res_unbound["skipped"])
            self.assertEqual(res_unbound["error"], "central_analyzer_not_configured")
            self.assertEqual(engine_unbound.list_proposals(), [])

            # 2. Central analyzer decides to stay silent -> zero interruption
            engine_silent = ProactiveEngine(
                store_path=Path(tmp) / "silent.json",
                analyzer=lambda **_kw: {"silent": True},
            )
            res_silent = engine_silent.observe("VS Code", text_excerpt="日常编辑中")
            self.assertTrue(res_silent["ok"])
            self.assertTrue(res_silent["skipped"])
            self.assertEqual(res_silent["reason"], "central_agent_silent")
            self.assertEqual(engine_silent.list_proposals(), [])

    def test_time_is_not_invented_and_incomplete_events_cannot_be_approved(self):
        now = datetime(2026, 12, 31, 23, 55, tzinfo=CST)
        self.assertEqual(explicit_start("明天下午3点半答辩", now).isoformat(), "2027-01-01T15:30:00+08:00")
        self.assertEqual(explicit_start("明天下午 15:00 联调", now).hour, 15)
        for raw in ("明天评审", "10:30 开会", "2026-02-30 10:30 评审", "今天或明天 14:00"):
            self.assertIsNone(explicit_start(raw, now))
        with tempfile.TemporaryDirectory() as tmp:
            # Central analyzer returns a fabricated timestamp for ambiguous text -> anti-hallucination guard strips it
            engine = ProactiveEngine(
                store_path=Path(tmp) / "p.json",
                analyzer=lambda **_kw: {
                    "title": "待补日期或时间 · 群聊",
                    "summary": "明天评审",
                    "category": "schedule",
                    "action_type": "create_calendar_event",
                    "action_label": "写入日历",
                    "action_payload": {"title": "架构评审", "start_at": "2026-12-15T10:00:00+08:00"},
                    "provider": "central_agent",
                },
            )
            prop = engine.observe("群聊", text_excerpt="明天评审")["proposal"]
            self.assertEqual(prop["action_payload"]["start_at"], "")
            self.assertFalse(engine.decide("approve", prop["id"])["ok"])
            self.assertFalse(engine.complete(prop["id"], True)["ok"])
            # Invalid time edit is rejected without corrupting state
            self.assertFalse(engine.update_proposal(prop["id"], {"start_at": "not-a-date"})["ok"])
            # Valid in-place edit unlocks approval
            edited = engine.update_proposal(
                prop["id"], {"title": "架构评审", "start_at": "2027-01-01T14:30:00+08:00"}
            )
            self.assertTrue(edited["ok"])
            self.assertEqual(edited["proposal"]["action_payload"]["start_at"], "2027-01-01T14:30:00+08:00")
            self.assertTrue(edited["proposal"]["title"].startswith("待办日程"))
            approved = engine.decide("approve", prop["id"])
            self.assertTrue(approved["ok"])
            # Cannot edit after approval
            self.assertFalse(engine.update_proposal(prop["id"], {"title": "篡改"})["ok"])

    def test_observe_approve_and_complete_calendar_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "proposals.json"
            events = []
            engine = ProactiveEngine(
                store_path=store,
                env_file=Path(tmp) / "missing.env",
                on_update=lambda p: events.append((p.id, p.status)),
            )
            res = engine.observe(
                window_title="微信 - 项目群",
                process_name="WeChat.exe",
                text_excerpt="明天上午10点举行地瓜派方案答辩评审",
                source="pc_panel",
                force=True,
                structured_proposal={
                    "title": "地瓜派方案答辩评审",
                    "summary": "明天上午10点举行地瓜派方案答辩评审",
                    "category": "schedule",
                    "action_type": "create_calendar_event",
                    "action_label": "写入日历",
                    "action_payload": {
                        "title": "地瓜派方案答辩评审",
                        "start_at": "2026-12-28T10:00:00+08:00",
                    },
                    "provider": "central_agent",
                },
            )
            self.assertTrue(res["ok"])
            self.assertFalse(res["skipped"])
            prop = res["proposal"]
            self.assertEqual(prop["action_type"], "create_calendar_event")
            self.assertEqual(prop["status"], "pending_approval")
            self.assertIn("start_at", prop["action_payload"])

            dec = engine.decide("approve", proposal_id=prop["id"], approved_by="touch_7inch")
            self.assertTrue(dec["ok"])
            self.assertEqual(dec["proposal"]["status"], "approved")
            self.assertEqual(dec["proposal"]["approved_by"], "touch_7inch")
            self.assertFalse(engine.decide("approve", prop["id"])["ok"])
            self.assertFalse(engine.decide("reject", prop["id"])["ok"])

            done = engine.complete(prop["id"], ok=True, result_text="已写入本地日历并同步到7寸屏")
            self.assertTrue(done["ok"])
            self.assertEqual(done["proposal"]["status"], "executed")
            stages = [ev["stage"] for ev in done["proposal"]["audit_events"]]
            self.assertEqual(stages, ["approved", "side_effect_recorded", "verified"])
            self.assertFalse(engine.complete(prop["id"], ok=False)["ok"])

            # Verify persistence across reload
            reloaded = ProactiveEngine(store_path=store, env_file=Path(tmp) / "missing.env")
            listed = reloaded.list_proposals()
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["status"], "executed")
            self.assertEqual(len(events), 3)

    def test_auto_watch_dedupes_within_cooldown(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = ProactiveEngine(
                store_path=Path(tmp) / "proposals.json",
                env_file=Path(tmp) / "missing.env",
                auto_dedupe_window_s=60.0,
                analyzer=lambda **_kw: {
                    "title": "复制核心结论",
                    "summary": "提炼要点供粘贴",
                    "category": "research",
                    "action_type": "copy_clipboard",
                    "action_label": "复制",
                    "action_payload": {"clipboard_text": "1. 核心结论"},
                    "provider": "central_agent",
                },
            )
            r1 = engine.observe("VS Code", "Code.exe", "测试上下文", source="auto_watch", force=False)
            r2 = engine.observe("VS Code", "Code.exe", "测试上下文", source="auto_watch", force=False)
            self.assertFalse(r1["skipped"])
            self.assertTrue(r2["skipped"])
            self.assertEqual(r1["proposal"]["action_type"], "copy_clipboard")

    def test_stale_running_on_board_recovers_to_failed_on_reload(self):
        import json

        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "proposals.json"
            engine = ProactiveEngine(store_path=store, env_file=Path(tmp) / "missing.env")
            created = engine.observe(
                window_title="终端",
                text_excerpt="执行板端任务",
                force=True,
                structured_proposal={
                    "title": "板端分析任务",
                    "summary": "执行板端任务",
                    "action_type": "dispatch_dsh",
                    "action_label": "交给板端执行",
                    "action_payload": {"prompt": "分析日志"},
                    "provider": "central_agent",
                },
            )
            pid = created["proposal"]["id"]
            # Simulate a process crash while status was running_on_board
            raw = json.loads(store.read_text(encoding="utf-8"))
            raw[0]["status"] = "running_on_board"
            store.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

            reloaded = ProactiveEngine(store_path=store, env_file=Path(tmp) / "missing.env")
            prop = reloaded.get_proposal(pid)
            self.assertIsNotNone(prop)
            self.assertEqual(prop.status, "failed")
            self.assertEqual(prop.error_detail, "board_restarted_during_execution")
            self.assertIsNone(reloaded.active_pending())


if __name__ == "__main__":
    unittest.main()

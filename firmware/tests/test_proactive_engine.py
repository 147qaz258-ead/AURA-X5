import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from proactive_engine import ProactiveEngine, explicit_start, CST  # noqa: E402
from datetime import datetime


class ProactiveEngineTests(unittest.TestCase):
    def test_time_is_not_invented_and_incomplete_events_cannot_be_approved(self):
        now = datetime(2026, 12, 31, 23, 55, tzinfo=CST)
        self.assertEqual(explicit_start("明天下午3点半答辩", now).isoformat(), "2027-01-01T15:30:00+08:00")
        self.assertEqual(explicit_start("明天下午 15:00 联调", now).hour, 15)
        for raw in ("明天评审", "10:30 开会", "2026-02-30 10:30 评审", "今天或明天 14:00"):
            self.assertIsNone(explicit_start(raw, now))
        with tempfile.TemporaryDirectory() as tmp:
            engine = ProactiveEngine(store_path=Path(tmp) / "p.json", allow_cloud=False)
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
            )
            r1 = engine.observe("VS Code", "Code.exe", "测试鼠标演示", source="auto_watch", force=False)
            r2 = engine.observe("VS Code", "Code.exe", "测试鼠标演示", source="auto_watch", force=False)
            self.assertFalse(r1["skipped"])
            self.assertTrue(r2["skipped"])
            self.assertEqual(r1["proposal"]["action_type"], "pc_safe_mouse_demo")

    def test_local_qwen_offline_inference_and_anti_hallucination_date_guard(self):
        class FakeLocalQwen:
            def __init__(self, reply: str):
                self.reply = reply
                self.calls = 0

            def chat(self, _user_text: str, system_prompt: str = "", max_tokens: int = 260) -> str:
                self.calls += 1
                return self.reply

        with tempfile.TemporaryDirectory() as tmp:
            # 1. Local Qwen2.5-1.5B handles semantic summary offline
            qwen_ok = FakeLocalQwen(
                '```json\n{"title":"整理答辩提纲","summary":"提炼3条核心亮点供复制","category":"research",'
                '"action_type":"copy_clipboard","action_label":"复制提纲","action_payload":{"clipboard_text":"1. 纯离线架构"}}\n```'
            )
            eng = ProactiveEngine(
                store_path=Path(tmp) / "p1.json",
                allow_cloud=False,
                prefer_local_llm=True,
                local_llm_client=qwen_ok,
            )
            res = eng.observe("设计笔记", "Code.exe", "帮我提炼一下 AURA-X5 亮点", force=True)
            self.assertEqual(qwen_ok.calls, 1)
            self.assertEqual(res["proposal"]["provider"], "rdk_qwen2.5_1.5b")
            self.assertEqual(res["proposal"]["action_type"], "copy_clipboard")

            # 2. Fabricated calendar timestamp from 1.5B is stripped when source lacks explicit date+time
            qwen_hallucinated = FakeLocalQwen(
                '{"title":"项目评审","summary":"明天评审","category":"schedule","action_type":"create_calendar_event",'
                '"action_label":"写入日历","action_payload":{"title":"项目评审","start_at":"2026-12-15T10:00:00+08:00"}}'
            )
            eng2 = ProactiveEngine(
                store_path=Path(tmp) / "p2.json",
                allow_cloud=False,
                prefer_local_llm=True,
                local_llm_client=qwen_hallucinated,
            )
            res2 = eng2.observe("群聊", "WeChat.exe", "明天评审", force=True)
            self.assertEqual(res2["proposal"]["provider"], "rdk_qwen2.5_1.5b")
            self.assertEqual(res2["proposal"]["action_payload"]["start_at"], "")
            self.assertFalse(eng2.decide("approve", res2["proposal"]["id"])["ok"])


if __name__ == "__main__":
    unittest.main()

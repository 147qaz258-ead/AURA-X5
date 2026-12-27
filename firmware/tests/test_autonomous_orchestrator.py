"""End-to-end tests for AutonomousOrchestrator, Servo Trace, WakeupScheduler, and Memory Consolidation."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from firmware.agent_telemetry import AgentEventStream, AgentTaskStore, ModelPoolConfig, WakeupScheduler
from firmware.autonomous_orchestrator import AutonomousOrchestrator
from firmware.face_follow.servo_controller import ServoController
from firmware.local_memory_service import LocalMemoryEngine, LocalMemoryStore


class _FakeTurntableStatus:
    connected = True
    interface_available = True
    output_active = True
    backend = "mock"
    feedback_available = False
    command_accepted = True
    error = None


class _FakeTurntable:
    is_connected = True

    def __init__(self) -> None:
        self.last = 90.0

    def set_angle(self, deg: float) -> float:
        self.last = float(deg)
        return self.last

    def stop_output(self) -> None:
        pass

    def status(self):
        return _FakeTurntableStatus()


class AutonomousOrchestratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.cfg = ModelPoolConfig(path=self.tmp_dir / "models.json")
        self.cfg.update({"primary_chat_model": "local_qwen"})
        self.events = AgentEventStream(maxlen=100)
        self.wakeups = WakeupScheduler(store_path=self.tmp_dir / "wakeups.json", event_stream=self.events)
        self.tasks = AgentTaskStore(path=self.tmp_dir / "tasks.json")
        self.servo = ServoController(_FakeTurntable())
        self.servo.set_trace_callback(
            lambda tr: self.events.emit("servo_controller", "servo_move" if tr["ok"] else "servo_rejected", tr["reason"], detail=tr)
        )

    def tearDown(self) -> None:
        self.wakeups.stop()
        self._tmp.cleanup()

    def test_local_qwen_fail_fast_without_silent_fallback(self) -> None:
        def failing_llm(**_kwargs):
            raise ConnectionRefusedError("local 1.5B offline")

        orch = AutonomousOrchestrator(
            model_config=self.cfg,
            event_stream=self.events,
            wakeup_scheduler=self.wakeups,
            llm_caller=failing_llm,
        )
        turn = orch.run_turn("帮我查一下今天安排", source="test")
        self.assertFalse(turn["ok"])
        self.assertEqual(turn["model_tier"], "local_qwen")
        self.assertIn("ConnectionRefusedError", turn["error"])
        self.assertEqual(turn["final_reply"], "")

    def test_autonomous_servo_tool_call_and_trace(self) -> None:
        calls_seen = []

        def fake_llm(**kwargs):
            calls_seen.append(kwargs["model"])
            if len(calls_seen) == 1:
                return {
                    "choices": [{
                        "finish_reason": "stop",
                        "message": {
                            "content": '<tool_call>{"name":"servo_control","arguments":{"delta_deg":60,"reason":"用户要求向左转60度"}}</tool_call>'
                        },
                    }]
                }
            return {"choices": [{"finish_reason": "stop", "message": {"content": "已经自主向左转了60度，目前朝向150度。"}}]}

        def exec_tool(name: str, args: dict):
            if name == "servo_control":
                return self.servo.move_relative(float(args["delta_deg"]), source="agent", force=True, reason=args["reason"], actor="orchestrator")
            return {"ok": False, "error": f"unexpected:{name}"}

        orch = AutonomousOrchestrator(
            model_config=self.cfg,
            event_stream=self.events,
            wakeup_scheduler=self.wakeups,
            llm_caller=fake_llm,
            tool_executor=exec_tool,
            context_provider=lambda _q: {"time": "2026-12-26T15:50:00+08:00", "servo_angle": self.servo.angle, "recalled_memories": [{"id": "m1", "summary": "用户偏好左转测试"}]},
        )
        turn = orch.run_turn("请你转到左边60度", source="voice")
        self.assertTrue(turn["ok"])
        self.assertEqual(self.servo.angle, 150.0)
        self.assertEqual(len(turn["tool_calls"]), 1)
        self.assertEqual(turn["tool_calls"][0]["name"], "servo_control")
        self.assertEqual(len(turn["injected_context"]["live_context"]["recalled_memories"]), 1)
        trace = self.servo.recent_trace(5)
        self.assertEqual(len(trace), 1)
        self.assertEqual(trace[0]["from_angle"], 90.0)
        self.assertEqual(trace[0]["applied_angle"], 150.0)
        self.assertEqual(trace[0]["actor"], "orchestrator")
        self.assertIn("向左转60度", trace[0]["reason"])

    def test_local_model_delegates_to_cloud_worker_and_schedules_wakeup(self) -> None:
        import os

        self.cfg.update({
            "primary_chat_model": "local_qwen",
            "local_qwen": {"base_url": "http://127.0.0.1:18082/v1/chat/completions", "model": "test-local-model"},
            "cloud_llm": {"base_url": "https://example.invalid/v1/chat/completions", "model": "test-cloud-model", "api_key_env": "AURA_CLOUD_API_KEY"},
        })
        old_key = os.environ.get("AURA_CLOUD_API_KEY")
        os.environ["AURA_CLOUD_API_KEY"] = "test-key-for-unit-test"
        try:
            round_n = {"n": 0}

            def fake_llm(**kwargs):
                model = kwargs["model"]
                if model == self.cfg.get()["cloud_llm"]["model"]:
                    return {"choices": [{"finish_reason": "stop", "message": {"content": "云端大模型已完成电脑日志分析并生成清理步骤。"}}]}
                round_n["n"] += 1
                if round_n["n"] == 1:
                    return {
                        "choices": [{
                            "finish_reason": "tool_calls",
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "tc1",
                                        "type": "function",
                                        "function": {
                                            "name": "delegate_to_worker",
                                            "arguments": '{"goal":"检查电脑构建日志并整理问题","need_pc_control":true,"worker_role":"pc_operator"}',
                                        },
                                    },
                                    {
                                        "id": "tc2",
                                        "type": "function",
                                        "function": {
                                            "name": "schedule_wakeup",
                                            "arguments": '{"goal":"复查电脑日志处理进度并汇报","after_seconds":2}',
                                        },
                                    },
                                ],
                            },
                        }]
                    }
                return {"choices": [{"finish_reason": "stop", "message": {"content": "已转交给大模型和电脑工坊处理，并设好2秒后自动醒来向你汇报。"}}]}

            pc_calls = []
            orch = AutonomousOrchestrator(
                model_config=self.cfg,
                event_stream=self.events,
                wakeup_scheduler=self.wakeups,
                task_store=self.tasks,
                llm_caller=fake_llm,
                tool_executor=lambda name, args: (pc_calls.append((name, args)) or {"ok": True, "proposal_id": "prop-1"}),
                memory_reader=lambda _q, _l: [{"id": "m1", "created_at": "2026-12-26T16:00", "source_type": "project", "anchored_memory": "离线记忆优先"}],
            )
            turn = orch.run_turn("帮我处理一下电脑里的日志，等会汇报给我", source="console")
            self.assertTrue(turn["ok"])
            self.assertEqual(len([c for c in pc_calls if c[0] == "delegate_to_worker"]), 1)
            self.assertEqual(len([c for c in pc_calls if c[0] == "memory_write"]), 1)
            self.assertEqual(len(self.tasks.list_tasks()), 1)
            self.assertEqual(self.tasks.list_tasks()[0]["memories_used"], 1)
            self.assertEqual(len(self.wakeups.list_jobs()), 1)

            # Verify emergent central proactive pulse speaks & reports via callback
            spoken = []
            orch._on_proactive_report = lambda text, reason: spoken.append((text, reason))
            pulse = orch.run_proactive_pulse(reason="test_pulse", force_speak=True)
            self.assertTrue(pulse["ok"])
            self.assertTrue(pulse["spoke"])
            self.assertEqual(len(spoken), 1)

            # Verify playground snapshot reflects dynamic subagent
            snap = self.events.active_workers_snapshot()
            self.assertTrue(any(d["id"] == "subagent:pc_operator" for d in snap["dynamic_agents"]))

            # Trigger wakeup due now
            fired = self.wakeups.tick_once(now_ts=time.time() + 10.0)
            self.assertEqual(len(fired), 1)
            self.assertEqual(fired[0]["status"], "fired")
        finally:
            if old_key is None:
                os.environ.pop("AURA_CLOUD_API_KEY", None)
            else:
                os.environ["AURA_CLOUD_API_KEY"] = old_key

    def test_memory_consolidation_and_pc_bidirectional_sync(self) -> None:
        store = LocalMemoryStore(self.tmp_dir / "mem.db")
        engine = LocalMemoryEngine(store=store)
        sync_res = engine.sync_from_pc([
            {"id": "pc-1", "title": "AURA架构决策", "content": "主对话先用本地1.5B自主转接大模型", "memory_type": "decision"},
            {"id": "pc-2", "title": "舵机目标", "content": "支持自由角度控制与白盒轨迹追踪", "memory_type": "project"},
        ])
        self.assertTrue(sync_res["ok"])
        self.assertEqual(sync_res["added"], 2)
        # Idempotent second sync
        sync_again = engine.sync_from_pc([
            {"id": "pc-1", "title": "AURA架构决策", "content": "主对话先用本地1.5B自主转接大模型", "memory_type": "decision"},
        ])
        self.assertEqual(sync_again["added"], 0)
        self.assertEqual(sync_again["skipped"], 1)

        cons = engine.consolidate(limit=10)
        self.assertTrue(cons["ok"])
        self.assertEqual(cons["reviewed_count"], 2)
        self.assertEqual(cons["memory"]["source_type"], "memory_consolidation")


if __name__ == "__main__":
    unittest.main()

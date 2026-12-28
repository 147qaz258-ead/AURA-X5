"""Tests for Phase 1: thin atomic body tools, physical safety belt, and blackbox trajectory."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from firmware.agent_core import SafetyGatedAgentCore
from firmware.blackbox_trace import BlackboxTraceLogger
from firmware.body_safety_belt import ALLOWED_CARD_ACTION_TYPES, PhysicalSafetyBelt, SchemaValidationError
from firmware.body_tools import (
    BODY_TOOL_NAMES,
    BODY_TOOL_SCHEMAS,
    BodyAtomicTools,
    forward_director_signal,
    notify_dsh_wake,
    should_wake_dsh_for_event,
)
from firmware.kiosk_state import build_initial_state, decide_displayed, expire_kiosk_card, sanitize_state_for_client


class _FakeServoOwner:
    available = True
    angle = 90.0

    def status(self) -> dict:
        return {"connected": True, "angle": self.angle}


class _ManualClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _make_buttons() -> list[dict[str, str]]:
    return [
        {"id": "btn_ok", "label": "记入日程", "intent": "accept"},
        {"id": "btn_later", "label": "稍后提醒", "intent": "snooze"},
        {"id": "btn_skip", "label": "忽略", "intent": "dismiss"},
    ]


class BodyToolsAndBlackboxTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.clock = _ManualClock(1000.0)
        self.core = SafetyGatedAgentCore(hid_kb_path=str(self.tmp_dir / "missing" / "hid"))
        self.state = build_initial_state(
            active_model_path=None,
            ocr_ready=False,
            servo_owner=_FakeServoOwner(),
            telemetry_dict={},
            director_snap={"state": "IDLE", "voice": {}, "gesture": {}},
        )
        self.state["window_title"] = "VS Code - aura_x5"
        self.state["user_present"] = True
        self.state["connected_pc"] = True
        self.servo_calls: list[dict] = []
        self.expr_calls: list[str] = []
        self.screen_broadcasts = 0
        self.trace_path = self.tmp_dir / "blackbox_traces.jsonl"
        self.tracer = BlackboxTraceLogger(log_path=self.trace_path)
        self.belt = PhysicalSafetyBelt(
            max_cards_per_hour=2,
            min_card_cooldown_s=60.0,
            failure_threshold=2,
            circuit_open_s=30.0,
            kill_check=lambda: self.core.kill_latched,
            privacy_check=lambda: bool(self.state.get("privacy_shield")),
            clock=self.clock,
        )
        self.tools = BodyAtomicTools(
            core=self.core,
            state_dict=self.state,
            safety_belt=self.belt,
            trace_logger=self.tracer,
            context_reader=lambda q, limit, inc: {
                "calendar": {
                    "online": True,
                    "stale": False,
                    "today_events": [{"id": "e1", "title": "项目联调", "start_time": "15:00"}],
                },
                "memories": [{"id": "m1", "summary": f"上下文命中:{q}"}] if inc else [],
            },
            servo_executor=self._exec_servo,
            expression_executor=self._exec_expr,
            on_screen_changed=self._on_screen,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _exec_servo(self, cmd: dict) -> dict:
        self.servo_calls.append(cmd)
        return {"ok": True, "angle": cmd.get("angle", 90.0)}

    def _exec_expr(self, expr: str) -> dict:
        self.expr_calls.append(expr)
        return {"ok": True, "state": expr}

    def _on_screen(self) -> None:
        self.screen_broadcasts += 1

    def test_tool_surface_has_at_most_five_tools_with_strict_schemas(self) -> None:
        self.assertLessEqual(len(BODY_TOOL_NAMES), 5)
        self.assertEqual(len(BODY_TOOL_NAMES), 4)
        self.assertEqual(len(BODY_TOOL_SCHEMAS), 4)
        contract_path = ROOT.parent / "contracts" / "aura-contract.json"
        expected_actions = set(json.loads(contract_path.read_text(encoding="utf-8"))["actions"].keys())
        self.assertEqual(set(ALLOWED_CARD_ACTION_TYPES), expected_actions)
        for spec in BODY_TOOL_SCHEMAS:
            self.assertEqual(spec["parameters"].get("additionalProperties"), False)

        # Unknown tool or unknown keys fail fast
        with self.assertRaises(SchemaValidationError):
            self.tools.invoke("nonexistent_tool", {})
        with self.assertRaises(SchemaValidationError):
            self.tools.invoke("read_body_context", {"unexpected": 1})
        # ACTION_CARD > 3 buttons or 0 buttons fail fast
        with self.assertRaises(SchemaValidationError):
            self.tools.invoke("screen_surface", {
                "mode": "ACTION_CARD",
                "trace_id": "tr-1",
                "title": "标题",
                "reason": "理由",
                "buttons": [],
            })
        with self.assertRaises(SchemaValidationError):
            self.tools.invoke("screen_surface", {
                "mode": "ACTION_CARD",
                "trace_id": "tr-1",
                "title": "标题",
                "reason": "理由",
                "buttons": [
                    {"id": "b1", "label": "一", "intent": "accept"},
                    {"id": "b2", "label": "二", "intent": "snooze"},
                    {"id": "b3", "label": "三", "intent": "dismiss"},
                    {"id": "b4", "label": "四", "intent": "dismiss"},
                ],
            })
        # Duplicate button ids fail fast
        with self.assertRaises(SchemaValidationError):
            self.tools.invoke("screen_surface", {
                "mode": "ACTION_CARD",
                "trace_id": "tr-1",
                "title": "标题",
                "reason": "理由",
                "buttons": [
                    {"id": "dup", "label": "采纳", "intent": "accept"},
                    {"id": "dup", "label": "忽略", "intent": "dismiss"},
                ],
            })
        # Servo out of bounds or conflicting commands fail fast
        with self.assertRaises(SchemaValidationError):
            self.tools.invoke("body_feedback", {"servo_angle": 180})
        with self.assertRaises(SchemaValidationError):
            self.tools.invoke("body_feedback", {"servo_angle": 90, "servo_delta_deg": 10})
        with self.assertRaises(SchemaValidationError):
            self.tools.invoke("body_feedback", {"servo_angle": float("nan")})
        with self.assertRaises(SchemaValidationError):
            self.tools.invoke("body_feedback", {})

    def test_safety_belt_enforces_cooldown_hourly_cap_privacy_kill_and_circuit_breaker(self) -> None:
        # 1) First card succeeds
        r1 = self.tools.invoke("screen_surface", {
            "mode": "ACTION_CARD",
            "trace_id": "tr-c1",
            "title": "会议即将开始",
            "reason": "日历显示 15:00 有项目联调且你正在写代码。",
            "buttons": _make_buttons(),
        })
        self.assertTrue(r1["ok"])

        # 2) Immediate second card blocked by cooldown
        r2 = self.tools.invoke("screen_surface", {
            "mode": "ACTION_CARD",
            "trace_id": "tr-c2",
            "title": "第二张卡片",
            "reason": "冷却期内应被拦截。",
            "buttons": _make_buttons(),
        })
        self.assertFalse(r2["ok"])
        self.assertTrue(r2["blocked"])
        self.assertEqual(r2["error"], "card_cooldown_active")
        self.assertGreater(r2["retry_after_s"], 0.0)

        # 3) After cooldown passes, second card succeeds
        self.clock.advance(65.0)
        r3 = self.tools.invoke("screen_surface", {
            "mode": "ACTION_CARD",
            "trace_id": "tr-c3",
            "title": "冷却后卡片",
            "reason": "已过最短冷却间隔。",
            "buttons": _make_buttons(),
        })
        self.assertTrue(r3["ok"])

        # 4) After another cooldown, 3rd card in same hour hits hourly cap (max=2)
        self.clock.advance(65.0)
        r4 = self.tools.invoke("screen_surface", {
            "mode": "ACTION_CARD",
            "trace_id": "tr-c4",
            "title": "超小时上限卡片",
            "reason": "单小时已满 2 次上限。",
            "buttons": _make_buttons(),
        })
        self.assertFalse(r4["ok"])
        self.assertTrue(r4["blocked"])
        self.assertEqual(r4["error"], "hourly_card_limit_exceeded")

        # 5) Rolling 1-hour window clears after 3600s
        self.clock.advance(3601.0)
        r5 = self.tools.invoke("screen_surface", {
            "mode": "ACTION_CARD",
            "trace_id": "tr-c5",
            "title": "一小时后恢复",
            "reason": "滑动窗口已清空。",
            "buttons": _make_buttons(),
        })
        self.assertTrue(r5["ok"])

        # 6) Privacy shield masks context snapshot and blocks proactive cards
        self.clock.advance(120.0)
        self.state["privacy_shield"] = True
        ctx_priv = self.tools.invoke("read_body_context", {"trace_id": "tr-priv"})
        self.assertTrue(ctx_priv["ok"])
        self.assertEqual(ctx_priv["context"]["desktop"]["window_title"], "")
        self.assertEqual(ctx_priv["context"]["calendar"]["today_events"], [])
        self.assertEqual(ctx_priv["context"]["memories"], [])

        r_priv = self.tools.invoke("screen_surface", {
            "mode": "ACTION_CARD",
            "trace_id": "tr-priv",
            "title": "隐私态拦截",
            "reason": "不应弹出。",
            "buttons": _make_buttons(),
        })
        self.assertFalse(r_priv["ok"])
        self.assertEqual(r_priv["error"], "privacy_shield_active")
        self.state["privacy_shield"] = False

        # 7) Kill-switch blocks hardware feedback
        self.core.trigger_kill_switch()
        r_kill = self.tools.invoke("body_feedback", {"servo_angle": 110, "trace_id": "tr-kill"})
        self.assertFalse(r_kill["ok"])
        self.assertEqual(r_kill["error"], "kill_switch_latched")
        self.core.reset_kill_latch()

        # 8) Consecutive hardware failures open the circuit breaker
        def _failing_servo(_cmd: dict) -> dict:
            raise OSError("pwm bus fault")

        self.tools._servo_executor = _failing_servo
        f1 = self.tools.invoke("body_feedback", {"servo_angle": 100, "trace_id": "tr-fuse"})
        self.assertFalse(f1["ok"])
        self.assertFalse(f1["blocked"])
        f2 = self.tools.invoke("body_feedback", {"servo_angle": 100, "trace_id": "tr-fuse"})
        self.assertFalse(f2["ok"])
        self.assertTrue(f2["blocked"])
        f3 = self.tools.invoke("body_feedback", {"servo_angle": 100, "trace_id": "tr-fuse"})
        self.assertFalse(f3["ok"])
        self.assertEqual(f3["error"], "hardware_circuit_open")

        # After circuit cooldown window, hardware call succeeds again and resets breaker
        self.clock.advance(31.0)
        self.tools._servo_executor = self._exec_servo
        ok_again = self.tools.invoke("body_feedback", {"servo_angle": 105, "expression": "HAPPY", "trace_id": "tr-fuse"})
        self.assertTrue(ok_again["ok"])
        self.assertEqual(self.expr_calls[-1], "HAPPY")

    def test_blackbox_jsonl_links_wakeup_decision_tools_and_kiosk_feedback_by_trace_id(self) -> None:
        # Case A: SILENT decision stays quiet and writes complete trace
        ctx_s = self.tools.invoke("read_body_context", {"memory_query": "代码"})
        tid_silent = ctx_s["trace_id"]
        res_s = self.tools.invoke("sleep_silent", {
            "trace_id": tid_silent,
            "reason": "用户正在专注编码，无紧急截止项。",
            "next_check_hint_s": 300,
        })
        self.assertTrue(res_s["ok"])
        self.assertEqual(self.state["action_type"], "standby")
        self.assertEqual(self.belt.budget_snapshot()["hourly_used"], 0)

        # Case B: TIMELINE_NOTE silently logs without disturbing screen or card budget
        ctx_n = self.tools.invoke("read_body_context", {})
        tid_note = ctx_n["trace_id"]
        res_n = self.tools.invoke("screen_surface", {
            "mode": "TIMELINE_NOTE",
            "trace_id": tid_note,
            "title": "记录项目进度",
            "note": "已完成 Phase 1 原子工具接口设计",
            "source": "dsh_central_brain",
        })
        self.assertTrue(res_n["ok"])
        self.assertEqual(self.state["action_type"], "standby")
        self.assertEqual(self.belt.budget_snapshot()["hourly_used"], 0)

        # Case C: ACTION_CARD -> 7-inch touch clicks (accept, snooze, dismiss) all write back to same trace_id
        for raw_click, expected_feedback, expected_btn in (
            ("approve", "accept", "btn_ok"),
            ("snooze", "snooze", "btn_later"),
            ("reject", "dismiss", "btn_skip"),
        ):
            self.clock.advance(3700.0)
            ctx_c = self.tools.invoke("read_body_context", {"memory_query": "联调"})
            tid = ctx_c["trace_id"]
            card_res = self.tools.invoke("screen_surface", {
                "mode": "ACTION_CARD",
                "trace_id": tid,
                "title": f"测试卡片-{raw_click}",
                "reason": "跨上下文发现你即将联调。",
                "buttons": _make_buttons(),
            })
            self.assertTrue(card_res["ok"])
            self.assertEqual(self.state["active_trace_id"], tid)
            self.assertEqual(len(self.state["card_buttons"]), 3)

            # Remote clients must not see active_trace_id or approval_id
            remote_view = sanitize_state_for_client(self.state, is_local_kiosk=False)
            self.assertIsNone(remote_view["active_trace_id"])
            self.assertEqual(remote_view["card_buttons"], [])

            approval_id = self.state["approval_id"]
            decided = decide_displayed(
                self.core,
                self.state,
                raw_click,
                approval_id,
                approved_by="touch_7inch",
                on_feedback=self.tools.record_kiosk_feedback,
            )
            self.assertIsNotNone(decided)
            self.assertEqual(self.state["action_type"], "standby")
            self.assertIsNone(self.state["active_trace_id"])
            self.assertEqual(self.state["card_buttons"], [])

            # Reload from JSONL file on disk (proves crash-safe persistence + trace_id linkage)
            reloaded = BlackboxTraceLogger(log_path=self.trace_path)
            rec = reloaded.get_trace(tid)
            self.assertIsNotNone(rec)
            for required_key in (
                "trace_id",
                "timestamp",
                "context_snapshot",
                "brain_decision",
                "tool_calls",
                "user_feedback",
            ):
                self.assertIn(required_key, rec)
            self.assertEqual(rec["brain_decision"]["kind"], "ACTION_CARD")
            self.assertEqual(rec["user_feedback"]["feedback"], expected_feedback)
            self.assertEqual(rec["user_feedback"]["raw_decision"], raw_click)
            self.assertEqual(rec["user_feedback"]["button_id"], expected_btn)
            self.assertEqual(rec["user_feedback"]["actor"], "touch_7inch")
            self.assertEqual(rec["user_feedback"]["proposal_id"], card_res["proposal_id"])

        # Case D: Untouched card timeout also writes back snooze feedback to trace_id
        self.clock.advance(3700.0)
        tid_timeout = self.tools.invoke("read_body_context", {})["trace_id"]
        self.tools.invoke("screen_surface", {
            "mode": "ACTION_CARD",
            "trace_id": tid_timeout,
            "title": "超时卡片",
            "reason": "无人点击应自动延后并回写。",
            "buttons": _make_buttons(),
            "ttl_s": 10.0,
        })
        exp = self.state["proposal_expires_at"]
        self.assertTrue(
            expire_kiosk_card(self.core, self.state, now=exp + 1.0, on_feedback=self.tools.record_kiosk_feedback)
        )
        timeout_rec = BlackboxTraceLogger(log_path=self.trace_path).get_trace(tid_timeout)
        self.assertEqual(timeout_rec["user_feedback"]["feedback"], "snooze")
        self.assertEqual(timeout_rec["user_feedback"]["actor"], "kiosk_timeout")

        # Every single line in the raw JSONL file is valid JSON containing all 6 schema keys
        raw_lines = [ln for ln in self.trace_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertGreaterEqual(len(raw_lines), 8)
        for line in raw_lines:
            parsed = json.loads(line)
            self.assertTrue(
                {"trace_id", "timestamp", "context_snapshot", "brain_decision", "tool_calls", "user_feedback"}.issubset(
                    parsed.keys()
                )
            )

    def test_loopback_http_api_roundtrip_with_hdmi_server(self) -> None:
        from firmware import hdmi_server as hub
        from firmware.calendar_sync import CalendarSync
        from firmware.kiosk_state import reset_kiosk_to_standby

        with tempfile.TemporaryDirectory() as tmp:
            cal = CalendarSync(Path(tmp))
            fresh_core = SafetyGatedAgentCore(hid_kb_path=str(Path(tmp) / "missing" / "hid"))
            with patch.object(hub, "core", fresh_core):
                reset_kiosk_to_standby(hub.core, hub.state_dict)
                server, port = hub.start_http_server(0, calendar=cal)
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                base = f"http://127.0.0.1:{port}"

                # 1) Discover tool schemas via GET /api/body/tools
                with urllib.request.urlopen(f"{base}/api/body/tools", timeout=3) as resp:
                    tools_body = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(tools_body["ok"])
                self.assertEqual([t["name"] for t in tools_body["tools"]], list(BODY_TOOL_NAMES))

                # 2) Invoke read_body_context + screen_surface(ACTION_CARD) via POST /api/body/invoke
                def _post_invoke(tool: str, arguments: dict) -> tuple[int, dict]:
                    req = urllib.request.Request(
                        f"{base}/api/body/invoke",
                        data=json.dumps({"tool": tool, "arguments": arguments}, ensure_ascii=False).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    try:
                        with urllib.request.urlopen(req, timeout=3) as r:
                            return r.status, json.loads(r.read().decode("utf-8"))
                    except urllib.error.HTTPError as err:
                        return err.code, json.loads(err.read().decode("utf-8"))

                code_ctx, res_ctx = _post_invoke("read_body_context", {"include_memories": False})
                self.assertEqual(code_ctx, 200)
                tid = res_ctx["trace_id"]

                # 2a) TIMELINE_NOTE persists to real local timeline_notes.jsonl on disk
                code_note, res_note = _post_invoke("screen_surface", {
                    "mode": "TIMELINE_NOTE",
                    "trace_id": tid,
                    "title": "静默时间线落盘",
                    "note": "验证 _write_note 真实持久化到 timeline_notes.jsonl",
                    "source": "dsh_central_brain",
                })
                self.assertEqual(code_note, 200)
                self.assertTrue(res_note["ok"])
                self.assertTrue(res_note.get("note_id"))
                notes_file = Path(tmp) / "timeline_notes.jsonl"
                self.assertEqual(Path(res_note["persisted_path"]), notes_file)
                self.assertTrue(notes_file.is_file())
                persisted_lines = [
                    json.loads(ln) for ln in notes_file.read_text(encoding="utf-8").splitlines() if ln.strip()
                ]
                self.assertEqual(len(persisted_lines), 1)
                self.assertEqual(persisted_lines[0]["note_id"], res_note["note_id"])
                self.assertEqual(persisted_lines[0]["title"], "静默时间线落盘")
                self.assertEqual(persisted_lines[0]["note"], "验证 _write_note 真实持久化到 timeline_notes.jsonl")
                self.assertEqual(persisted_lines[0]["source"], "dsh_central_brain")
                self.assertTrue(persisted_lines[0]["timestamp"])

                code_card, res_card = _post_invoke("screen_surface", {
                    "mode": "ACTION_CARD",
                    "trace_id": tid,
                    "title": "回环测试卡片",
                    "reason": "由板端常驻大脑经回环原子工具弹出。",
                    "buttons": _make_buttons(),
                })
                self.assertEqual(code_card, 200)
                self.assertTrue(res_card["ok"])
                self.assertEqual(hub.state_dict["active_trace_id"], tid)

                # 3) Cooldown returns HTTP 429
                code_cd, res_cd = _post_invoke("screen_surface", {
                    "mode": "ACTION_CARD",
                    "trace_id": tid,
                    "title": "冷却测试",
                    "reason": "立即再次弹卡应返回 429。",
                    "buttons": _make_buttons(),
                })
                self.assertEqual(code_cd, 429)
                self.assertEqual(res_cd["error"], "card_cooldown_active")

                # 4) Invalid schema returns HTTP 400
                code_bad, _ = _post_invoke("screen_surface", {"mode": "ACTION_CARD", "trace_id": tid})
                self.assertEqual(code_bad, 400)

                # 5) Simulate 7-inch touch click -> resets to standby and writes back to same trace_id
                aid = hub.state_dict["approval_id"]
                self.assertIsNotNone(hub._decide_displayed("approve", aid, approved_by="touch_7inch"))
                self.assertEqual(hub.state_dict["action_type"], "standby")

                # 6) Query GET /api/body/traces/<trace_id> -> full closed loop
                with urllib.request.urlopen(f"{base}/api/body/traces/{tid}", timeout=3) as resp:
                    trace_body = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(trace_body["ok"])
                tr = trace_body["trace"]
                self.assertEqual(tr["trace_id"], tid)
                self.assertEqual(tr["brain_decision"]["kind"], "ACTION_CARD")
                self.assertEqual(tr["user_feedback"]["feedback"], "accept")
                self.assertEqual(tr["user_feedback"]["proposal_id"], res_card["proposal_id"])

    def test_recent_interactions_feedback_loop_visible_in_next_read_body_context(self) -> None:
        # 1) Pop ACTION_CARD -> user clicks dismiss on 7-inch screen
        ctx1 = self.tools.invoke("read_body_context", {"include_memories": False})
        tid1 = ctx1["trace_id"]
        card1 = self.tools.invoke(
            "screen_surface",
            {
                "mode": "ACTION_CARD",
                "trace_id": tid1,
                "title": "写代码休息提醒",
                "reason": "你已经连续专注 90 分钟，要不要喝口水？",
                "buttons": _make_buttons(),
            },
        )
        self.assertTrue(card1["ok"])
        aid1 = self.state["approval_id"]
        dec1 = decide_displayed(
            self.core,
            self.state,
            "reject",
            aid1,
            approved_by="touch_7inch",
            on_feedback=self.tools.record_kiosk_feedback,
            button_id="btn_skip",
        )
        self.assertIsNotNone(dec1)

        # 2) Next read_body_context immediately exposes the dismiss feedback
        ctx2 = self.tools.invoke("read_body_context", {"include_memories": False})
        interactions = ctx2["context"]["recent_interactions"]
        hit1 = next((item for item in interactions if item.get("trace_id") == tid1), None)
        self.assertIsNotNone(hit1, f"dismiss feedback missing from recent_interactions: {interactions}")
        self.assertEqual(hit1["decision_kind"], "ACTION_CARD")
        self.assertEqual(hit1["title"], "写代码休息提醒")
        self.assertEqual(hit1["user_feedback"]["feedback"], "dismiss")
        self.assertEqual(hit1["user_feedback"]["button_id"], "btn_skip")
        self.assertEqual(hit1["user_feedback"]["actor"], "touch_7inch")

        # 3) Advance cooldown -> pop second card -> user clicks snooze -> both feedbacks visible
        self.clock.advance(65.0)
        tid2 = ctx2["trace_id"]
        card2 = self.tools.invoke(
            "screen_surface",
            {
                "mode": "ACTION_CARD",
                "trace_id": tid2,
                "title": "联调会议提醒",
                "reason": "10 分钟后开始项目联调。",
                "buttons": _make_buttons(),
            },
        )
        self.assertTrue(card2["ok"])
        dec2 = decide_displayed(
            self.core,
            self.state,
            "snooze",
            self.state["approval_id"],
            approved_by="touch_7inch",
            on_feedback=self.tools.record_kiosk_feedback,
            button_id="btn_later",
        )
        self.assertIsNotNone(dec2)

        ctx3 = self.tools.invoke("read_body_context", {"include_memories": False})
        by_tid = {item["trace_id"]: item for item in ctx3["context"]["recent_interactions"]}
        self.assertEqual(by_tid[tid2]["user_feedback"]["feedback"], "snooze")
        self.assertEqual(by_tid[tid2]["user_feedback"]["button_id"], "btn_later")
        self.assertEqual(by_tid[tid1]["user_feedback"]["feedback"], "dismiss")

        # 4) Privacy shield hides recent_interactions
        self.state["privacy_shield"] = True
        ctx_priv = self.tools.invoke("read_body_context", {"include_memories": False})
        self.assertEqual(ctx_priv["context"]["recent_interactions"], [])

    def test_wake_noise_filtering_and_loud_failure_reporting(self) -> None:
        from firmware.agent_telemetry import SHARED_EVENT_STREAM

        # High-frequency telemetry streams and routine service heartbeats must NOT wake dsh
        self.assertFalse(should_wake_dsh_for_event({"topic": "voice.energy", "rms": 0.2}))
        self.assertFalse(should_wake_dsh_for_event({"topic": "voice.state", "state": "IDLE", "prev": "LISTENING"}))
        self.assertFalse(should_wake_dsh_for_event({"topic": "voice.utterance", "reason": "idle_timeout"}))
        self.assertFalse(should_wake_dsh_for_event({"topic": "gesture.position", "x": 12}))
        self.assertFalse(should_wake_dsh_for_event({"topic": "gesture.ready", "heartbeat": True}))
        self.assertFalse(should_wake_dsh_for_event({"topic": "custom.status", "heartbeat": True}))
        self.assertFalse(should_wake_dsh_for_event({"topic": "input.gesture", "kind": "position"}))
        self.assertFalse(should_wake_dsh_for_event({"topic": "input.touch"}, {"lightweight": True}))
        self.assertTrue(should_wake_dsh_for_event({"topic": "input.gesture", "kind": "flick_right"}, {"lightweight": False}))

        # forward_director_signal ignores None / non-sensor dicts and forwards sensor_signal
        self.assertFalse(forward_director_signal(None, source="vision_loop"))
        self.assertFalse(forward_director_signal({"type": "other"}, source="vision_loop"))
        with patch("firmware.body_tools.notify_dsh_wake") as mock_wake:
            ok = forward_director_signal(
                {"type": "sensor_signal", "signal": "user_arrived", "facts": {"was_absent_s": 35.0}},
                source="vision_loop",
            )
            self.assertTrue(ok)
            mock_wake.assert_called_once()
            self.assertEqual(mock_wake.call_args.args[0], "user_arrived")
            self.assertEqual(mock_wake.call_args.kwargs["source"], "vision_loop")

        # Unreachable dsh wake must report an explicit error event on SHARED_EVENT_STREAM (never silent)
        seq_before = SHARED_EVENT_STREAM.latest_seq()
        worker = notify_dsh_wake(
            "test_unreachable_signal",
            source="unit_test",
            wake_url="http://127.0.0.1:1/wake",
            timeout_s=0.25,
        )
        worker.join(timeout=3.0)
        new_events = SHARED_EVENT_STREAM.recent_events(since_seq=seq_before, agent="resident_dsh", kind="wake_error")
        self.assertTrue(new_events, "Expected explicit wake_error event on SHARED_EVENT_STREAM when dsh is offline")
        self.assertEqual(new_events[-1]["status"], "error")
        self.assertEqual(new_events[-1]["detail"]["signal_type"], "test_unreachable_signal")


if __name__ == "__main__":
    unittest.main()

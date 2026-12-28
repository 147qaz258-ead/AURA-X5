"""Tests for Track B Step 1: white-box stations, :3081/:18083 telemetry probes, /api/telemetry/live, and /api/agent/traces."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.request
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from firmware import hdmi_server as hub
from firmware.agent_core import SafetyGatedAgentCore
from firmware.agent_telemetry import AgentEventStream
from firmware.calendar_sync import CalendarSync
from firmware.kiosk_state import reset_kiosk_to_standby
from firmware.telemetry_collector import TelemetryCollector


def _start_stub_health_server(payload: dict) -> tuple[ThreadingHTTPServer, int]:
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, _fmt: str, *_args) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/health":
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_response(404)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_port


class TelemetryAndHubTests(unittest.TestCase):
    def test_whitebox_stations_include_resident_dsh_and_system1_without_legacy_orchestrator(self) -> None:
        stream = AgentEventStream(maxlen=50)
        snap = stream.active_workers_snapshot()
        station_ids = [s["id"] for s in snap["stations"]]
        self.assertIn("resident_dsh", station_ids)
        self.assertIn("system1_gate", station_ids)
        self.assertNotIn("orchestrator", station_ids)
        self.assertNotIn("worker_llm", station_ids)

        stream.emit("resident_dsh", "wake_user_chat", "已转发信号 user_chat 至板端常驻 dsh (ok)")
        stream.emit("system1_gate", "screen_filtered", "System 1 拦截静态画面，节省 Token", status="skipped")
        snap2 = stream.active_workers_snapshot()
        by_id = {s["id"]: s for s in snap2["stations"]}
        self.assertEqual(by_id["resident_dsh"]["state"], "active")
        self.assertEqual(by_id["system1_gate"]["state"], "active")
        self.assertIn("节省 Token", by_id["system1_gate"]["last_summary"])

    def test_telemetry_collector_probes_3081_and_optional_18083_gently(self) -> None:
        dsh_srv, dsh_port = _start_stub_health_server({
            "ok": True,
            "resident": True,
            "agent_id": "aura-board-brain-main",
            "wake_port": 3081,
            "body_base_url": "http://127.0.0.1:18080",
            "tools": ["read_body_context", "screen_surface", "body_feedback", "sleep_silent"],
        })
        self.addCleanup(dsh_srv.server_close)
        self.addCleanup(dsh_srv.shutdown)

        # System 1 disabled (unreachable port) -> gently marked disabled, no crash
        collector = TelemetryCollector(
            dsh_wake_url=f"http://127.0.0.1:{dsh_port}/wake",
            system1_health_url="http://127.0.0.1:1/health",
        )
        snap = collector.snapshot(
            state_dict={"privacy_shield": False, "kill_latched": False},
            follow_status={"mode": "idle"},
            soc_temp_c=46.5,
            proactive_proposals=[],
        )
        self.assertTrue(snap["ok"])
        self.assertTrue(snap["services"]["aura-dsh"])
        ai = snap["ai_modules"]
        self.assertTrue(ai["dsh_active"])
        self.assertEqual(ai["dsh_port"], 3081)
        self.assertEqual(ai["dsh_status"], "resident_ready")
        self.assertEqual(len(ai["resident_dsh"]["tools"]), 4)
        self.assertFalse(ai["system1_gate"]["enabled"])
        self.assertEqual(ai["system1_gate"]["status"], "disabled")

        # When System 1 :18083/health IS online -> reported ready
        s1_srv, s1_port = _start_stub_health_server({
            "ok": True,
            "status": "ready",
            "model": "system1-bpu-fast",
            "filtered_count": 12,
        })
        self.addCleanup(s1_srv.server_close)
        self.addCleanup(s1_srv.shutdown)

        collector_s1 = TelemetryCollector(
            dsh_wake_url=f"http://127.0.0.1:{dsh_port}/wake",
            system1_health_url=f"http://127.0.0.1:{s1_port}/health",
        )
        s1_snap = collector_s1.sample_system1_gate(force=True)
        self.assertTrue(s1_snap["enabled"])
        self.assertTrue(s1_snap["online"])
        self.assertEqual(s1_snap["status"], "ready")
        self.assertEqual(s1_snap["filtered_count"], 12)

    def test_http_endpoints_serve_live_telemetry_and_blackbox_traces_with_system1_signals(self) -> None:
        dsh_srv, dsh_port = _start_stub_health_server({
            "ok": True,
            "resident": True,
            "agent_id": "aura-board-brain-main",
            "wake_port": 3081,
            "provider": "board-provider",
            "model": "board-model-v1",
            "tools": ["read_body_context", "screen_surface", "body_feedback", "sleep_silent"],
        })
        self.addCleanup(dsh_srv.server_close)
        self.addCleanup(dsh_srv.shutdown)

        with tempfile.TemporaryDirectory() as tmp:
            cal = CalendarSync(Path(tmp))
            fresh_core = SafetyGatedAgentCore(hid_kb_path=str(Path(tmp) / "missing" / "hid"))
            env_patch = {
                "AURA_DSH_WAKE_URL": f"http://127.0.0.1:{dsh_port}/wake",
                "AURA_SYSTEM1_HEALTH_URL": "http://127.0.0.1:1/health",
                "AURA_MIN_CARD_COOLDOWN_S": "120",
                "AURA_MAX_CARDS_PER_HOUR": "6",
            }
            with patch.dict(os.environ, env_patch, clear=False), patch.object(hub, "core", fresh_core):
                reset_kiosk_to_standby(hub.core, hub.state_dict)
                server, port = hub.start_http_server(0, calendar=cal)
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                base = f"http://127.0.0.1:{port}"

                # Record a real closed-loop trace via body tools + 7-inch touch feedback
                ctx_res = hub.ACTIVE_BODY_TOOLS.invoke("read_body_context", {"include_memories": False})
                tid = ctx_res["trace_id"]
                hub.ACTIVE_BODY_TOOLS.invoke(
                    "screen_surface",
                    {
                        "mode": "ACTION_CARD",
                        "trace_id": tid,
                        "title": "项目联调提醒",
                        "reason": "15:00 有项目联调且你当前正在编码。",
                        "buttons": [
                            {"id": "btn_go", "label": "立刻查看", "intent": "accept"},
                            {"id": "btn_snooze", "label": "稍后提醒", "intent": "snooze"},
                        ],
                    },
                )
                aid = hub.state_dict["approval_id"]
                hub._decide_displayed("snooze", aid, approved_by="touch_7inch", button_id="btn_snooze")

                # Append a Track-A System 1 filtered trace directly to blackbox_traces.jsonl
                trace_path = Path(tmp) / "blackbox_traces.jsonl"
                s1_record = {
                    "trace_id": "tr-s1-filtered-01",
                    "timestamp": "2026-12-28T20:00:00.000+08:00",
                    "source": "pc_screen",
                    "context_snapshot": {"desktop": {"window_title": "VS Code - main.py"}},
                    "system1_signals": {
                        "decision": "filter",
                        "passed": False,
                        "confidence": 0.94,
                        "tokens_saved": 820,
                        "reason": "静态编码画面无异常变化",
                    },
                    "brain_decision": {"kind": "SILENT", "reason": "System 1 快筛已拦截，未唤醒大脑"},
                    "tool_calls": [],
                    "user_feedback": None,
                }
                with trace_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(s1_record, ensure_ascii=False) + "\n")

                # 1. /api/telemetry/live must return 200 OK (zero 404)
                with urllib.request.urlopen(f"{base}/api/telemetry/live", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    tele = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(tele["ok"])
                self.assertTrue(tele["ai_modules"]["dsh_active"])
                self.assertEqual(tele["ai_modules"]["dsh_port"], 3081)
                self.assertFalse(tele["ai_modules"]["system1_gate"]["enabled"])

                # 2. /api/agent/traces exposes both dsh trace (with user_feedback & button_id) and System 1 trace
                with urllib.request.urlopen(f"{base}/api/agent/traces?limit=20", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    traces_body = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(traces_body["ok"])
                by_tid = {t["trace_id"]: t for t in traces_body["traces"]}
                self.assertIn(tid, by_tid)
                self.assertEqual(by_tid[tid]["brain_decision"]["kind"], "ACTION_CARD")
                self.assertEqual(by_tid[tid]["user_feedback"]["feedback"], "snooze")
                self.assertEqual(by_tid[tid]["user_feedback"]["button_id"], "btn_snooze")
                self.assertIn("tr-s1-filtered-01", by_tid)
                self.assertEqual(by_tid["tr-s1-filtered-01"]["system1_signals"]["tokens_saved"], 820)

                # 3. /api/agent/overview returns real resident_dsh runtime + safety_belt + blackbox_traces
                with urllib.request.urlopen(f"{base}/api/agent/overview", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    ov = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(ov["ok"])
                self.assertTrue(ov["resident_dsh"]["online"])
                self.assertEqual(ov["resident_dsh"]["model"], "board-model-v1")
                self.assertEqual(len(ov["resident_dsh"]["tools"]), 4)
                self.assertEqual(ov["safety_belt"]["hourly_used"], 1)
                self.assertEqual(ov["safety_belt"]["hourly_limit"], 6)
                self.assertGreater(ov["safety_belt"]["cooldown_remaining_s"], 0.0)
                self.assertGreaterEqual(len(ov["blackbox_traces"]), 2)


if __name__ == "__main__":
    unittest.main()

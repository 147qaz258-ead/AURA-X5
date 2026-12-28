"""Step 3A Phase 2 E2E integration test: real resident `dsh` AgentLoop + BodyToolsHTTP + 7-inch kiosk reset + blackbox JSONL."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = ROOT.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from firmware import hdmi_server as hub
from firmware.agent_core import SafetyGatedAgentCore
from firmware.blackbox_trace import BlackboxTraceLogger
from firmware.body_tools import probe_resident_dsh_health, send_dsh_wake_sync
from firmware.calendar_sync import CalendarSync
from firmware.kiosk_state import reset_kiosk_to_standby


def _find_node_binary() -> str:
    bundled = REPO_ROOT / "tools" / "node-v24.14.0-win-x64" / "node.exe"
    if bundled.is_file():
        return str(bundled)
    found = shutil.which("node")
    if found:
        return found
    raise RuntimeError("node runtime not found for resident dsh E2E test")


class ResidentDshControlInversionE2ETests(unittest.TestCase):
    def test_resident_dsh_autonomous_silent_and_action_card_feedback_closed_loop(self) -> None:
        runner = ROOT / "dsh_plugin" / "aura-board-brain" / "e2e_runner.mjs"
        self.assertTrue(runner.is_file(), f"missing resident dsh runner: {runner}")

        with tempfile.TemporaryDirectory() as tmp:
            cal = CalendarSync(Path(tmp))
            fresh_core = SafetyGatedAgentCore(hid_kb_path=str(Path(tmp) / "missing" / "hid"))
            env_patch = {
                "AURA_MIN_CARD_COOLDOWN_S": "0",
                "AURA_MAX_CARDS_PER_HOUR": "10",
            }
            with patch.dict(os.environ, env_patch, clear=False), patch.object(hub, "core", fresh_core):
                reset_kiosk_to_standby(hub.core, hub.state_dict)
                hub.state_dict["window_title"] = "VS Code - aura_x5"
                hub.state_dict["user_present"] = True
                server, body_port = hub.start_http_server(0, calendar=cal)
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                body_base = f"http://127.0.0.1:{body_port}"

                # Boot genuine resident `dsh` Cordis runtime hosting @aura/dsh-plugin-board-brain
                node_bin = _find_node_binary()
                dsh_env = dict(os.environ)
                dsh_env["AURA_BODY_API_URL"] = body_base
                dsh_env["AURA_DSH_WAKE_PORT"] = "0"
                proc = subprocess.Popen(
                    [node_bin, str(runner)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    env=dsh_env,
                )

                def _cleanup_dsh() -> None:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()

                self.addCleanup(_cleanup_dsh)

                ready_line = proc.stdout.readline().strip() if proc.stdout else ""
                if not ready_line.startswith("READY "):
                    stderr_out = proc.stderr.read() if proc.stderr else ""
                    self.fail(f"resident dsh failed to boot: stdout={ready_line!r} stderr={stderr_out!r}")
                ready_info = json.loads(ready_line[len("READY "):])
                wake_port = int(ready_info["wake_port"])
                wake_url = f"http://127.0.0.1:{wake_port}/wake"

                # Health probe confirms resident dsh is active
                self.assertTrue(probe_resident_dsh_health(wake_url))

                # ------------------------------------------------------------------
                # Path 1: Anti-interruption (SILENT)
                # ------------------------------------------------------------------
                silent_tid = "tr-e2e-silent-001"
                wake_s = send_dsh_wake_sync(
                    "pc_window_heartbeat",
                    source="e2e_test",
                    trace_id=silent_tid,
                    wait=True,
                    wake_url=wake_url,
                    timeout_s=15.0,
                    payload={
                        "window_title": "VS Code - 专注编码中",
                        "expect_action": "SILENT",
                        "silent_reason": "用户正在专注编码，无紧急截止项。",
                    },
                )
                self.assertTrue(wake_s.get("ok"), f"silent wake failed: {wake_s}")
                self.assertEqual(wake_s["trace_id"], silent_tid)
                # 7-inch kiosk remains untouched in STANDBY
                self.assertEqual(hub.state_dict["action_type"], "standby")
                self.assertIsNone(hub.state_dict["approval_id"])

                # Verify blackbox JSONL on disk records SILENT with full context & tool_calls
                trace_file = Path(tmp) / "blackbox_traces.jsonl"
                reloaded = BlackboxTraceLogger(log_path=trace_file)
                rec_s = reloaded.get_trace(silent_tid)
                self.assertIsNotNone(rec_s, f"file_exists={trace_file.exists()} traces={reloaded.list_traces(10)}")
                self.assertEqual(rec_s["brain_decision"]["kind"], "SILENT")
                self.assertEqual(
                    [c["tool"] for c in rec_s["tool_calls"]],
                    ["read_body_context", "sleep_silent"],
                )
                self.assertIsNone(rec_s["user_feedback"])

                # ------------------------------------------------------------------
                # Path 2: Proactive ACTION_CARD -> 7-inch click -> STANDBY reset -> blackbox writeback
                # ------------------------------------------------------------------
                for idx, (raw_click, expected_feedback) in enumerate(
                    (("approve", "accept"), ("snooze", "snooze"), ("reject", "dismiss")),
                    start=1,
                ):
                    card_tid = f"tr-e2e-card-00{idx}"
                    wake_c = send_dsh_wake_sync(
                        "calendar_changed",
                        source="e2e_test",
                        trace_id=card_tid,
                        wait=True,
                        wake_url=wake_url,
                        timeout_s=15.0,
                        payload={
                            "expect_action": "ACTION_CARD",
                            "card_title": f"联调提醒-{raw_click}",
                            "card_reason": "日历显示 10 分钟后有项目联调且你当前在写代码。",
                        },
                    )
                    self.assertTrue(wake_c.get("ok"), f"card wake failed: {wake_c}")
                    self.assertEqual(hub.state_dict["active_trace_id"], card_tid)
                    self.assertEqual(hub.state_dict["status_banner"], "PENDING APPROVAL")
                    aid = hub.state_dict["approval_id"]
                    self.assertTrue(aid)

                    # Simulate 7-inch touch click -> state machine resets cleanly to STANDBY
                    dec = hub._decide_displayed(raw_click, aid, approved_by="touch_7inch")
                    self.assertIsNotNone(dec)
                    self.assertEqual(hub.state_dict["action_type"], "standby")
                    self.assertIsNone(hub.state_dict["approval_id"])
                    self.assertIsNone(hub.state_dict["active_trace_id"])

                    # Query via loopback BodyToolsHTTP AND direct JSONL reload
                    with urllib.request.urlopen(f"{body_base}/api/body/traces/{card_tid}", timeout=3) as resp:
                        http_trace = json.loads(resp.read().decode("utf-8"))["trace"]
                    disk_trace = BlackboxTraceLogger(log_path=trace_file).get_trace(card_tid)
                    for rec in (http_trace, disk_trace):
                        self.assertIsNotNone(rec)
                        self.assertEqual(rec["trace_id"], card_tid)
                        self.assertTrue(rec["context_snapshot"])
                        self.assertEqual(rec["brain_decision"]["kind"], "ACTION_CARD")
                        self.assertEqual(
                            [c["tool"] for c in rec["tool_calls"]],
                            ["read_body_context", "screen_surface"],
                        )
                        self.assertEqual(rec["user_feedback"]["feedback"], expected_feedback)
                        self.assertEqual(rec["user_feedback"]["raw_decision"], raw_click)
                        self.assertEqual(rec["user_feedback"]["actor"], "touch_7inch")

    def test_prod_runner_boots_real_pi_ai_adapter_and_returns_turn_outcome(self) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading

        runner = ROOT / "dsh_plugin" / "aura-board-brain" / "prod_runner.mjs"
        self.assertTrue(runner.is_file(), f"missing production runner: {runner}")

        llm_requests: list[dict] = []

        class _OpenAICompatStub(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *_args) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                llm_requests.append(body)
                call_num = len(llm_requests)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()

                def _emit(chunk: dict) -> None:
                    self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8"))
                    self.wfile.flush()

                if call_num == 1:
                    _emit({
                        "id": "chatcmpl-1",
                        "object": "chat.completion.chunk",
                        "model": body.get("model", "aura-test-model"),
                        "choices": [{
                            "index": 0,
                            "delta": {
                                "role": "assistant",
                                "tool_calls": [{
                                    "index": 0,
                                    "id": "call_prod_ctx_1",
                                    "type": "function",
                                    "function": {
                                        "name": "read_body_context",
                                        "arguments": json.dumps({"trace_id": "tr-prod-001", "include_memories": False}),
                                    },
                                }],
                            },
                            "finish_reason": None,
                        }],
                    })
                    _emit({
                        "id": "chatcmpl-1",
                        "object": "chat.completion.chunk",
                        "model": body.get("model", "aura-test-model"),
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                    })
                else:
                    _emit({
                        "id": "chatcmpl-2",
                        "object": "chat.completion.chunk",
                        "model": body.get("model", "aura-test-model"),
                        "choices": [{
                            "index": 0,
                            "delta": {"role": "assistant", "content": "已核实板端状态，当前桌面安静无打扰。"},
                            "finish_reason": None,
                        }],
                    })
                    _emit({
                        "id": "chatcmpl-2",
                        "object": "chat.completion.chunk",
                        "model": body.get("model", "aura-test-model"),
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    })
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        llm_srv = ThreadingHTTPServer(("127.0.0.1", 0), _OpenAICompatStub)
        llm_thread = threading.Thread(target=llm_srv.serve_forever, daemon=True)
        llm_thread.start()
        self.addCleanup(llm_srv.server_close)
        self.addCleanup(llm_srv.shutdown)
        llm_base = f"http://127.0.0.1:{llm_srv.server_port}/v1"

        with tempfile.TemporaryDirectory() as tmp:
            cal = CalendarSync(Path(tmp))
            fresh_core = SafetyGatedAgentCore(hid_kb_path=str(Path(tmp) / "missing" / "hid"))
            with patch.object(hub, "core", fresh_core):
                reset_kiosk_to_standby(hub.core, hub.state_dict)
                server, body_port = hub.start_http_server(0, calendar=cal)
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)

                node_bin = _find_node_binary()
                env = dict(os.environ)
                env.update({
                    "AURA_BODY_API_URL": f"http://127.0.0.1:{body_port}",
                    "AURA_DSH_WAKE_PORT": "0",
                    "AURA_LLM_PROVIDER": "local-compat",
                    "AURA_LLM_MODEL": "aura-test-model",
                    "AURA_LLM_API": "openai-completions",
                    "AURA_LLM_BASE_URL": llm_base,
                    "AURA_LLM_API_KEY_ENV": "AURA_TEST_API_KEY",
                    "AURA_TEST_API_KEY": "sk-local-test-key",
                })
                proc = subprocess.Popen(
                    [node_bin, str(runner)],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    env=env,
                )

                def _cleanup_prod() -> None:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()

                self.addCleanup(_cleanup_prod)

                ready_line = proc.stdout.readline().strip() if proc.stdout else ""
                if not ready_line.startswith("READY "):
                    stderr_out = proc.stderr.read() if proc.stderr else ""
                    self.fail(f"prod_runner failed to boot: stdout={ready_line!r} stderr={stderr_out!r}")
                info = json.loads(ready_line[len("READY "):])
                wake_url = f"http://127.0.0.1:{int(info['wake_port'])}/wake"
                self.assertTrue(probe_resident_dsh_health(wake_url))

                wake_res = send_dsh_wake_sync(
                    "user_chat",
                    source="voice",
                    trace_id="tr-prod-001",
                    wait=True,
                    wake_url=wake_url,
                    timeout_s=20.0,
                    payload={"text": "现在状态怎么样？"},
                )
                self.assertTrue(wake_res.get("ok"), f"prod_runner wake failed: {wake_res}")
                self.assertTrue(wake_res.get("turn_ok"))
                self.assertEqual(wake_res.get("reply"), "已核实板端状态，当前桌面安静无打扰。")
                tool_names = [t.get("name") for t in (wake_res.get("tool_calls") or [])]
                self.assertIn("read_body_context", tool_names)
                self.assertGreaterEqual(len(llm_requests), 2)


if __name__ == "__main__":
    unittest.main()

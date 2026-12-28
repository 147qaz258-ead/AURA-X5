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

                # Verify cross-end voice AgentRouter, /api/agent/chat, /api/agent/proactive_pulse, and /api/agent/turns
                from services.voice.agent_bridge import AgentRouter

                with patch.dict(os.environ, {"AURA_DSH_WAKE_URL": wake_url}, clear=False):
                    server2, hub_port = hub.start_http_server(0, calendar=cal)
                    self.addCleanup(server2.server_close)
                    self.addCleanup(server2.shutdown)
                    hub_base = f"http://127.0.0.1:{hub_port}"

                    router = AgentRouter(hub_url=hub_base)
                    voice_reply = router.ask("帮我看看现在状态", timeout=20.0)
                    self.assertIn("已核实板端状态", voice_reply.text)
                    self.assertNotIn("empty reply", voice_reply.text)

                    # Verify /api/agent/turns recorded the chat turn
                    with urllib.request.urlopen(f"{hub_base}/api/agent/turns?limit=10", timeout=5) as resp:
                        turns_body = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(turns_body.get("ok"))
                    self.assertTrue(
                        any(t.get("final_reply") == "已核实板端状态，当前桌面安静无打扰。" for t in turns_body["turns"]),
                        f"Expected recorded turn in /api/agent/turns, got: {turns_body['turns']}",
                    )

                    # Verify /api/agent/proactive_pulse returns ok + reply
                    pulse_req = urllib.request.Request(
                        f"{hub_base}/api/agent/proactive_pulse",
                        data=json.dumps({"reason": "e2e_check", "force_speak": True}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(pulse_req, timeout=20) as resp:
                        pulse_body = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(pulse_body.get("ok"), f"proactive_pulse failed: {pulse_body}")
                    self.assertEqual(pulse_body.get("reply"), "已核实板端状态，当前桌面安静无打扰。")

    def test_proposal_observe_delegates_full_context_and_wakeup_failure_marks_failed(self) -> None:
        from firmware.agent_telemetry import AgentEventStream, ModelPoolConfig, WakeupScheduler
        from firmware.agent_hub import AgentHubService
        from firmware.proposal_rpc import ProposalService
        import asyncio

        with tempfile.TemporaryDirectory() as tmp:
            cal = CalendarSync(Path(tmp))
            svc = ProposalService(cal, lambda: False)
            svc._ensure_engine_locked()

            with patch("firmware.proposal_rpc.notify_dsh_wake") as mock_wake:
                res = svc.dispatch(
                    "observe",
                    {
                        "window_title": "微信 - 项目群",
                        "process_name": "WeChat.exe",
                        "text_excerpt": "明天上午 10 点评审地瓜派方案",
                        "preferred_action": "create_calendar_event",
                        "source": "pc_panel",
                        "force": True,
                    },
                )
            self.assertTrue(res.get("ok"), f"observe should delegate cleanly: {res}")
            self.assertEqual(res.get("delegated_to"), "resident_dsh")
            self.assertNotEqual(res.get("error"), "central_analyzer_not_configured")
            mock_wake.assert_called_once()
            sent_payload = mock_wake.call_args.kwargs["payload"]
            self.assertEqual(sent_payload["text_excerpt"], "明天上午 10 点评审地瓜派方案")
            self.assertEqual(sent_payload["preferred_action"], "create_calendar_event")

            # WakeupScheduler must mark job failed when resident dsh is unreachable
            ev_stream = AgentEventStream(log_path=Path(tmp) / "events.jsonl")
            sched = WakeupScheduler(store_path=Path(tmp) / "wakeups.json", event_stream=ev_stream)
            cfg = ModelPoolConfig(path=Path(tmp) / "models.json")
            hub_svc = AgentHubService(
                calendar_sync=cal,
                state_dict={},
                director=hub.director,
                follow_service=hub.follow_service,
                servo_owner=hub.servo_owner,
                voice_client=hub.voice_client,
                schedule_coro=lambda c: c.close(),
                broadcast_json=lambda _o: asyncio.sleep(0),
                broadcast_state=lambda: asyncio.sleep(0),
                model_config=cfg,
                event_stream=ev_stream,
                wakeup_scheduler=sched,
                dsh_wake_url="http://127.0.0.1:1/wake",
            )
            self.addCleanup(sched.stop)
            job = sched.schedule(goal="检查会议", after_seconds=1.0)
            fired = sched.tick_once(now_ts=job["trigger_at_ts"] + 5.0)
            self.assertEqual(len(fired), 1)
            self.assertEqual(fired[0]["status"], "failed")
            self.assertTrue(fired[0]["last_result"])
            self.assertIsNotNone(hub_svc)

    def test_kiosk_scenes_renders_custom_card_buttons_and_ws_records_button_id(self) -> None:
        import asyncio
        from firmware.ws_protocol import handle_ws_message

        # 1) Verify scenes.js renders custom card_buttons labels and sends button_id in ui_decision
        scenes_js = (ROOT / "ui_web" / "scenes.js").read_text(encoding="utf-8")
        self.assertIn("renderDecisionButtons", scenes_js)
        self.assertIn("data.card_buttons", scenes_js)
        self.assertIn("payload.button_id", scenes_js)
        node_bin = _find_node_binary()
        syntax_check = subprocess.run(
            [node_bin, "--check", str(ROOT / "ui_web" / "scenes.js")],
            capture_output=True,
            text=True,
        )
        self.assertEqual(syntax_check.returncode, 0, f"scenes.js syntax error: {syntax_check.stderr}")

        # 2) Verify ws_protocol ui_decision forwards button_id into blackbox_traces.jsonl
        with tempfile.TemporaryDirectory() as tmp:
            cal = CalendarSync(Path(tmp))
            fresh_core = SafetyGatedAgentCore(hid_kb_path=str(Path(tmp) / "missing" / "hid"))
            with patch.dict(os.environ, {"AURA_MIN_CARD_COOLDOWN_S": "0"}, clear=False), patch.object(hub, "core", fresh_core):
                reset_kiosk_to_standby(hub.core, hub.state_dict)
                server, _port = hub.start_http_server(0, calendar=cal)
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)

                ctx_res = hub.ACTIVE_BODY_TOOLS.invoke("read_body_context", {"include_memories": False})
                tid = ctx_res["trace_id"]
                hub.ACTIVE_BODY_TOOLS.invoke(
                    "screen_surface",
                    {
                        "mode": "ACTION_CARD",
                        "trace_id": tid,
                        "title": "自定义按钮卡片",
                        "reason": "验证自定义文案与 button_id 回写黑盒轨迹。",
                        "buttons": [
                            {"id": "btn_custom_go", "label": "立刻去开会", "intent": "accept"},
                            {"id": "btn_custom_later", "label": "十分钟后再说", "intent": "snooze"},
                        ],
                    },
                )
                aid = hub.state_dict["approval_id"]
                self.assertEqual(len(hub.state_dict["card_buttons"]), 2)

                async def _noop(*_args, **_kwargs) -> None:
                    return None

                asyncio.run(
                    handle_ws_message(
                        object(),
                        {"type": "ui_decision", "decision": "snooze", "approval_id": aid, "button_id": "btn_custom_later"},
                        core=hub.core,
                        state_dict=hub.state_dict,
                        bpu=None,
                        ocr_reviewer=hub.ocr_reviewer,
                        director=hub.director,
                        follow_service=hub.follow_service,
                        servo_owner=hub.servo_owner,
                        camera_owner=hub.camera_owner,
                        voice_client=hub.voice_client,
                        local_kiosk=lambda _ws: True,
                        display_proposal=hub._display_proposal,
                        decide_displayed=hub._decide_displayed,
                        apply_turntable=hub._apply_turntable_action,
                        sync_turntable=hub._sync_turntable_state,
                        sync_character=hub._sync_character_state,
                        append_history=hub.append_history,
                        append_memory=hub.append_memory,
                        broadcast_json=_noop,
                        broadcast_state=_noop,
                    )
                )
                rec = BlackboxTraceLogger(log_path=Path(tmp) / "blackbox_traces.jsonl").get_trace(tid)
                self.assertIsNotNone(rec)
                self.assertEqual(rec["user_feedback"]["feedback"], "snooze")
                self.assertEqual(rec["user_feedback"]["button_id"], "btn_custom_later")

    def test_resident_dsh_rapid_concurrent_wakes_never_collide_on_undefined_message_id(self) -> None:
        """Multiple rapid /wake signals queued back-to-back must each carry a unique message id (no HTTP 500)."""
        runner = ROOT / "dsh_plugin" / "aura-board-brain" / "e2e_runner.mjs"
        self.assertTrue(runner.is_file(), f"missing resident dsh runner: {runner}")

        with tempfile.TemporaryDirectory() as tmp:
            cal = CalendarSync(Path(tmp))
            fresh_core = SafetyGatedAgentCore(hid_kb_path=str(Path(tmp) / "missing" / "hid"))
            with patch.dict(os.environ, {"AURA_MIN_CARD_COOLDOWN_S": "0"}, clear=False), patch.object(hub, "core", fresh_core):
                reset_kiosk_to_standby(hub.core, hub.state_dict)
                server, body_port = hub.start_http_server(0, calendar=cal)
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                body_base = f"http://127.0.0.1:{body_port}"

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
                ready_line = proc.stdout.readline().strip()
                self.assertTrue(ready_line.startswith("READY "), f"unexpected ready line: {ready_line}")
                ready = json.loads(ready_line.removeprefix("READY "))
                wake_url = f"http://127.0.0.1:{ready['wake_port']}/wake"

                # Fire 4 rapid non-blocking wakes back-to-back so multiple messages sit in inbox["next-turn"] together
                results = [
                    send_dsh_wake_sync(
                        "sensor_event",
                        source="api_event",
                        payload={"topic": "input.gesture", "kind": "approach", "seq": idx},
                        trace_id=f"tr-burst-{idx}",
                        wait=False,
                        wake_url=wake_url,
                        timeout_s=5.0,
                    )
                    for idx in range(4)
                ]
                for idx, res in enumerate(results):
                    self.assertTrue(res.get("ok"), f"burst wake #{idx} failed: {res}")

                # Wait for queued turns to drain cleanly by issuing a final synchronous wake
                final_res = send_dsh_wake_sync(
                    "sensor_event",
                    source="api_event",
                    payload={"topic": "input.gesture", "kind": "leave", "seq": 99},
                    trace_id="tr-burst-final",
                    wait=True,
                    wake_url=wake_url,
                    timeout_s=15.0,
                )
                self.assertTrue(final_res.get("ok"), f"final burst wake failed: {final_res}")


if __name__ == "__main__":
    unittest.main()

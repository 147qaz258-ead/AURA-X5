"""Exercise the real kiosk and board proposal state machines without performing desktop actions."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from firmware import hdmi_server as hub


class ApprovalFlowTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        core = hub.SafetyGatedAgentCore(hid_kb_path=str(Path(folder.name) / "missing" / "hid"))
        self.enterContext(patch.object(hub, "core", core))
        self.enterContext(patch.dict(hub.state_dict, history=[], approval_id=None, privacy_shield=False))

    def offer(self, pid, actions=None):
        hub._display_proposal(hub.ActionProposal(pid, "保存", "内容", actions or [], "frame"))
        return hub.state_dict["approval_id"]

    def test_only_displayed_card_can_be_consumed_once(self):
        old = self.offer("a")
        new = self.offer("b")
        self.assertIsNone(hub._decide_displayed("approve", old))
        self.assertIsNone(hub._decide_displayed("invalid", new))
        self.assertIsNone(hub._decide_displayed("approve", None))
        self.assertEqual(hub._decide_displayed("approve", new),
                         {"type": "decision", "decision": "approve", "proposal_id": "b", "approved_by": "touch_7inch"})
        self.assertIsNone(hub._decide_displayed("approve", new))
        token = self.offer("c")
        self.assertEqual(hub._decide_displayed("reject", token)["decision"], "reject")
        self.assertIsNone(hub._decide_displayed("approve", token))

    def test_failure_privacy_and_latch_do_not_release_approval(self):
        token = self.offer("failed", [{"report": [0] * 8}])
        self.assertIsNone(hub._decide_displayed("approve", token))
        self.assertIn("BLOCKED", hub.state_dict["status_banner"])
        token = self.offer("blocked")
        with patch.dict(hub.state_dict, privacy_shield=True):
            self.assertIsNone(hub._decide_displayed("approve", token))
        hub.core.trigger_kill_switch()
        self.assertIsNone(hub._decide_displayed("approve", token))
        self.assertFalse(hub._execute_hub_action({"type": "proposal_decision", "decision": "approve"})["ok"])

    def test_confirmation_is_local_and_origin_scoped(self):
        peer = SimpleNamespace(remote_address=("127.0.0.1", 22), request_headers={"Origin": "http://127.0.0.1:18080"})
        self.assertTrue(hub._local_kiosk(peer))
        peer.remote_address = ("192.0.2.1", 22)
        self.assertFalse(hub._local_kiosk(peer))
        peer.remote_address = ("127.0.0.1", 22)
        peer.request_headers["Origin"] = "http://example.org"
        self.assertFalse(hub._local_kiosk(peer))

    def test_paired_proposal_projects_to_kiosk_and_accepts_touch_approval(self):
        from firmware.calendar_sync import CalendarSync
        from firmware.proposal_rpc import ProposalService

        with tempfile.TemporaryDirectory() as tmp:
            cal_dir = Path(tmp)
            (cal_dir / "calendar.key").write_text("11" * 32, encoding="utf-8")
            cal = CalendarSync(cal_dir)
            svc = ProposalService(
                cal,
                lambda: hub.state_dict["privacy_shield"] or hub.core.kill_latched,
                on_update=hub._on_paired_proposal_update,
            )
            with patch.object(hub, "ACTIVE_PROPOSALS", svc):
                engine = svc._ensure_engine_locked()
                created = engine.observe(
                    window_title="微信群",
                    text_excerpt="明天下午3点联调",
                    source="pc_panel",
                    force=True,
                    structured_proposal={
                        "title": "项目联调",
                        "summary": "明天下午3点联调",
                        "action_type": "create_calendar_event",
                        "action_label": "写入日历",
                        "action_payload": {"title": "项目联调", "start_at": "2026-12-28T15:00:00+08:00"},
                        "provider": "central_agent",
                    },
                )
                pid = created["proposal"]["id"]
                self.assertEqual(hub.state_dict["proposal_id"], pid)
                self.assertEqual(hub.state_dict["proposal_source"], "paired_proposal")
                token = hub.state_dict["approval_id"]
                self.assertTrue(token)

                res = hub._decide_displayed("approve", token)
                self.assertEqual(res, {"type": "decision", "decision": "approve", "proposal_id": pid, "approved_by": "touch_7inch"})
                updated = engine.get_proposal(pid)
                self.assertEqual(updated.status, "approved")
                self.assertEqual(updated.approved_by, "touch_7inch")
                self.assertIsNone(hub.state_dict["approval_id"])

    def test_ws_state_sanitization_protects_approval_and_previews_from_remote_clients(self):
        from firmware.kiosk_state import sanitize_state_for_client

        sample = {
            "approval_id": "secret-approval-token",
            "preview_b64": "ZmFrZS1zY3JlZW5zaG90",
            "memory_journal": [{"text": "私密笔记"}],
            "window_title": "银行网银 - Chrome",
            "proposal_source": "paired_proposal",
            "proposal_summary": "明天15点联调",
            "privacy_shield": False,
        }
        remote_view = sanitize_state_for_client(sample, is_local_kiosk=False)
        self.assertIsNone(remote_view["approval_id"])
        self.assertIsNone(remote_view["preview_b64"])
        self.assertEqual(remote_view["memory_journal"], [])
        self.assertEqual(remote_view["window_title"], "")
        self.assertNotIn("联调", remote_view["proposal_summary"])

        kiosk_view = sanitize_state_for_client(sample, is_local_kiosk=True)
        self.assertEqual(kiosk_view["approval_id"], "secret-approval-token")
        self.assertEqual(kiosk_view["preview_b64"], "ZmFrZS1zY3JlZW5zaG90")

        private_kiosk = sanitize_state_for_client({**sample, "privacy_shield": True}, is_local_kiosk=True)
        self.assertIsNone(private_kiosk["approval_id"])
        self.assertIsNone(private_kiosk["preview_b64"])

    def test_hub_actions_flow_through_board_capability_registry_and_respect_kill_switch(self):
        caps = hub.hub_capabilities.list_capabilities()
        cap_ids = {c["id"] for c in caps}
        self.assertIn("cap.board.servo", cap_ids)
        self.assertIn("cap.board.dispatch_task", cap_ids)

        hub.core.trigger_kill_switch()
        blocked = hub._execute_hub_action({"type": "servo", "action": "nod"})
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["error"], "kill_switch_latched")
        self.assertTrue(any(
            rec["capability_id"] == "cap.board.servo" and rec["reason"] == "kill_switch_latched"
            for rec in hub.hub_capabilities.recent_audit(10)
        ))

    def test_plaintext_ws_writes_are_rejected_and_paired_bridge_encrypts_events(self):
        import asyncio
        from firmware.calendar_sync import CalendarSync
        from firmware.ws_protocol import handle_ws_message
        from host.paired_client import PairedBoardClient

        remote_peer = SimpleNamespace(remote_address=("192.168.18.99", 5555), request_headers={})
        with patch.dict(hub.state_dict, window_title="ORIGINAL", connected_pc=False):
            asyncio.run(
                handle_ws_message(
                    remote_peer,
                    {"type": "host_heartbeat", "window_title": "SPOOFED"},
                    core=hub.core,
                    state_dict=hub.state_dict,
                    bpu=None,
                    ocr_reviewer=hub.ocr_reviewer,
                    director=hub.director,
                    follow_service=hub.follow_service,
                    servo_owner=hub.servo_owner,
                    voice_client=hub.voice_client,
                    local_kiosk=hub._local_kiosk,
                    display_proposal=hub._display_proposal,
                    decide_displayed=hub._decide_displayed,
                    apply_turntable=hub._apply_turntable_action,
                    sync_turntable=hub._sync_turntable_state,
                    sync_character=hub._sync_character_state,
                    append_history=hub.append_history,
                    append_memory=hub.append_memory,
                    broadcast_json=hub.broadcast_json,
                    broadcast_state=hub.broadcast_state,
                )
            )
            self.assertEqual(hub.state_dict["window_title"], "ORIGINAL")
            self.assertFalse(hub.state_dict["connected_pc"])

        with tempfile.TemporaryDirectory() as tmp:
            cal_dir = Path(tmp)
            key_hex = "22" * 32
            (cal_dir / "calendar.key").write_text(key_hex, encoding="utf-8")
            cal = CalendarSync(cal_dir)
            server, port = hub.start_http_server(0, calendar=cal)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

            client = PairedBoardClient(f"http://127.0.0.1:{port}", key_hex)
            hb = client.send_bridge("host_heartbeat", {"window_title": "PAIRED_WIN", "privacy_shield": False})
            self.assertTrue(hb["ok"])
            self.assertEqual(hub.state_dict["window_title"], "PAIRED_WIN")

            prop = client.send_bridge("proactive_proposal", {
                "title": "加密提案",
                "summary": "明天下午3点联调",
                "window_title": "VSCode",
                "provider": "pc_live_agent",
            })
            self.assertTrue(prop["ok"])
            pid = prop["proposal"]["id"]
            self.assertEqual(hub.state_dict["proposal_id"], pid)
            token = hub.state_dict["approval_id"]
            self.assertTrue(hub._decide_displayed("approve", token))

            polled = client.send_bridge("poll_decision", {"proposal_id": pid})
            self.assertTrue(polled["ok"])
            self.assertTrue(polled["approved"])
            self.assertEqual(polled["decision"], "approve")

    def test_proposal_state_machine_resets_to_standby_on_execute_fail_reject_snooze_and_timeout(self):
        from firmware.calendar_sync import CalendarSync
        from firmware.kiosk_state import expire_kiosk_card, reset_kiosk_to_standby
        from firmware.proposal_rpc import ProposalService

        with tempfile.TemporaryDirectory() as tmp:
            cal_dir = Path(tmp)
            (cal_dir / "calendar.key").write_text("33" * 32, encoding="utf-8")
            cal = CalendarSync(cal_dir)
            svc = ProposalService(
                cal,
                lambda: hub.state_dict["privacy_shield"] or hub.core.kill_latched,
                on_update=hub._on_paired_proposal_update,
            )

            def assert_standby():
                self.assertEqual(hub.state_dict["action_type"], "standby")
                self.assertEqual(hub.state_dict["status_banner"], "STANDBY")
                self.assertIsNone(hub.state_dict["proposal_id"])
                self.assertIsNone(hub.state_dict["approval_id"])
                self.assertEqual(hub.state_dict["proposal_title"], "")
                self.assertEqual(hub.state_dict["proposal_summary"], "")
                self.assertEqual(hub.state_dict["proposal_expires_at"], 0.0)
                self.assertIsNone(hub.core.current_proposal())

            def observe_one(title, action_type="create_calendar_event", payload=None):
                engine = svc._ensure_engine_locked()
                res = engine.observe(
                    window_title="项目群",
                    text_excerpt=title,
                    source="pc_panel",
                    force=True,
                    structured_proposal={
                        "title": title,
                        "summary": title,
                        "action_type": action_type,
                        "action_label": "确认执行",
                        "action_payload": payload or {"title": title, "start_at": "2026-12-28T15:00:00+08:00"},
                        "provider": "central_agent",
                    },
                )
                return res["proposal"]["id"]

            with patch.object(hub, "ACTIVE_PROPOSALS", svc):
                reset_kiosk_to_standby(hub.core, hub.state_dict)
                engine = svc._ensure_engine_locked()

                # 1) Approved -> PC complete(ok=True) -> executed -> deterministic standby reset
                pid_ok = observe_one("成功用例")
                self.assertEqual(hub.state_dict["proposal_id"], pid_ok)
                token = hub.state_dict["approval_id"]
                self.assertIsNotNone(hub._decide_displayed("approve", token))
                self.assertEqual(engine.get_proposal(pid_ok).status, "approved")
                self.assertEqual(hub.state_dict["status_banner"], "APPROVED")
                self.assertTrue(engine.complete(pid_ok, True, "已写入日历")["ok"])
                assert_standby()

                # 2) Approved -> PC complete(ok=False) -> failed -> deterministic standby reset
                pid_fail = observe_one("失败用例")
                token = hub.state_dict["approval_id"]
                self.assertIsNotNone(hub._decide_displayed("approve", token))
                self.assertTrue(engine.complete(pid_fail, False, "写入失败")["ok"])
                self.assertEqual(engine.get_proposal(pid_fail).status, "failed")
                assert_standby()

                # 3) Synchronous board notify_only approve -> executed immediately -> resets cleanly without APPROVED overwrite
                pid_notify = observe_one("轻提醒", action_type="notify_only", payload={})
                token = hub.state_dict["approval_id"]
                dec = hub._decide_displayed("approve", token)
                self.assertEqual(dec["decision"], "approve")
                self.assertEqual(engine.get_proposal(pid_notify).status, "executed")
                assert_standby()

                # 4) User reject / ignore -> rejected -> deterministic standby reset
                pid_rej = observe_one("忽略用例")
                token = hub.state_dict["approval_id"]
                dec = hub._decide_displayed("reject", token)
                self.assertEqual(dec["decision"], "reject")
                self.assertEqual(engine.get_proposal(pid_rej).status, "rejected")
                assert_standby()

                # 5) User snooze / defer -> kiosk resets to standby while proposal remains pending in engine
                pid_snooze = observe_one("延后用例")
                token = hub.state_dict["approval_id"]
                dec = hub._decide_displayed("snooze", token)
                self.assertEqual(dec["decision"], "snooze")
                self.assertEqual(engine.get_proposal(pid_snooze).status, "pending_approval")
                assert_standby()
                self.assertTrue(engine.decide("reject", pid_snooze)["ok"])

                # 6) Ignored pending card auto-snoozes on TTL expiry; approved card without PC receipt also expires cleanly
                pid_ttl = observe_one("超时用例")
                exp = hub.state_dict["proposal_expires_at"]
                self.assertGreater(exp, 0.0)
                self.assertFalse(expire_kiosk_card(hub.core, hub.state_dict, now=exp - 1.0))
                self.assertTrue(expire_kiosk_card(hub.core, hub.state_dict, now=exp + 0.5))
                self.assertEqual(engine.get_proposal(pid_ttl).status, "pending_approval")
                assert_standby()
                self.assertTrue(engine.decide("reject", pid_ttl)["ok"])

                pid_orphan = observe_one("PC断连回执超时")
                token = hub.state_dict["approval_id"]
                self.assertIsNotNone(hub._decide_displayed("approve", token))
                exp_exec = hub.state_dict["proposal_expires_at"]
                self.assertGreater(exp_exec, 0.0)
                self.assertTrue(expire_kiosk_card(hub.core, hub.state_dict, now=exp_exec + 0.5))
                assert_standby()

                # 7) Terminal cleanup still clears card state even while privacy_shield is active
                pid_priv = observe_one("隐私态终态清理")
                self.assertEqual(hub.state_dict["proposal_id"], pid_priv)
                hub.state_dict["privacy_shield"] = True
                self.assertTrue(engine.decide("reject", pid_priv)["ok"])
                self.assertEqual(hub.state_dict["action_type"], "standby")
                self.assertEqual(hub.state_dict["status_banner"], "PRIVACY SHIELD")
                self.assertIsNone(hub.state_dict["proposal_id"])
                hub.state_dict["privacy_shield"] = False

    def test_connected_pc_derives_connect_disconnect_reconnect_from_authenticated_channels(self):
        import json
        import secrets
        import time
        import urllib.request
        from firmware.calendar_sync import CalendarSync, SNAPSHOT_AAD
        from firmware.kiosk_state import PC_OFFLINE_AFTER_S, refresh_connected_pc, sanitize_state_for_client
        from host.paired_client import PairedBoardClient

        with tempfile.TemporaryDirectory() as tmp:
            cal_dir = Path(tmp)
            key_hex = "44" * 32
            (cal_dir / "calendar.key").write_text(key_hex, encoding="utf-8")
            cal = CalendarSync(cal_dir)
            hub.state_dict.pop("_pc_last_seen_mono", None)
            hub.state_dict["connected_pc"] = False
            hub.state_dict["preview_b64"] = None
            hub.state_dict["window_title"] = ""

            server, port = hub.start_http_server(0, calendar=cal)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            base_url = f"http://127.0.0.1:{port}"

            # Initially offline
            with urllib.request.urlopen(f"{base_url}/api/status", timeout=3) as resp:
                st0 = json.loads(resp.read().decode("utf-8"))["state"]
            self.assertFalse(st0["connected_pc"])
            self.assertNotIn("_pc_last_seen_mono", st0)

            # 1) Connect via authenticated /api/timeline calendar sync
            nonce = secrets.token_bytes(12)
            payload = json.dumps({
                "challenge": cal.challenge,
                "sent_at": int(time.time() * 1000),
                "events": [{"id": "ev-1", "title": "周会", "date": "2026-12-28", "start_time": "10:00"}],
            }).encode("utf-8")
            envelope = nonce + cal.cipher.encrypt(nonce, payload, SNAPSHOT_AAD)
            req = urllib.request.Request(
                f"{base_url}/api/timeline",
                data=envelope,
                headers={"Content-Type": "application/octet-stream"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
            self.assertTrue(hub.state_dict["connected_pc"])

            # 2) Disconnect after PC_OFFLINE_AFTER_S -> connected_pc flips False and clears stale preview/window
            hub.state_dict["preview_b64"] = "stale-frame"
            hub.state_dict["window_title"] = "VSCode"
            future = time.monotonic() + PC_OFFLINE_AFTER_S + 2.0
            changed = refresh_connected_pc(hub.state_dict, calendar=cal, now=future)
            self.assertTrue(changed)
            self.assertFalse(hub.state_dict["connected_pc"])
            self.assertIsNone(hub.state_dict["preview_b64"])
            self.assertEqual(hub.state_dict["window_title"], "")

            # 3) Reconnect via authenticated /api/proactive RPC -> True, then expires to False
            from firmware.proposal_rpc import REQUEST as PROP_REQ, REPLY as PROP_REPLY
            p_nonce = secrets.token_bytes(12)
            p_req = json.dumps({
                "op": "list",
                "args": {},
                "challenge": cal.challenge,
                "sent_at": int(time.time() * 1000),
            }).encode("utf-8")
            p_env = p_nonce + cal.cipher.encrypt(p_nonce, p_req, PROP_REQ)
            p_http = urllib.request.Request(
                f"{base_url}/api/proactive",
                data=p_env,
                headers={"Content-Type": "application/octet-stream"},
                method="POST",
            )
            with urllib.request.urlopen(p_http, timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                reply_raw = resp.read()
                reply_data = json.loads(cal.cipher.decrypt(reply_raw[:12], reply_raw[12:], PROP_REPLY)[12:])
                self.assertTrue(reply_data["ok"])
            self.assertTrue(hub.state_dict["connected_pc"])
            self.assertTrue(refresh_connected_pc(hub.state_dict, calendar=cal, now=time.monotonic() + PC_OFFLINE_AFTER_S + 2.0))
            self.assertFalse(hub.state_dict["connected_pc"])

            # 4) Reconnect via authenticated /api/bridge heartbeat -> True, then expires to False
            client = PairedBoardClient(base_url, key_hex)
            hb = client.send_bridge("host_heartbeat", {"window_title": "Browser", "privacy_shield": False})
            self.assertTrue(hb["ok"])
            self.assertTrue(hub.state_dict["connected_pc"])
            self.assertEqual(hub.state_dict["window_title"], "Browser")

            sanitized = sanitize_state_for_client(hub.state_dict, is_local_kiosk=True)
            self.assertNotIn("_pc_last_seen_mono", sanitized)
            self.assertTrue(sanitized["connected_pc"])

            later = time.monotonic() + PC_OFFLINE_AFTER_S + 2.0
            self.assertTrue(refresh_connected_pc(hub.state_dict, calendar=cal, now=later))
            self.assertFalse(hub.state_dict["connected_pc"])
            self.assertEqual(hub.state_dict["window_title"], "")

    def test_board_runs_standalone_without_pc_in_quiet_standby_without_errors(self):
        import contextlib
        import io
        import json
        import time
        import urllib.request
        from firmware.calendar_sync import CalendarSync
        from firmware.kiosk_state import expire_kiosk_card, refresh_connected_pc, reset_kiosk_to_standby

        with tempfile.TemporaryDirectory() as tmp:
            # Unpaired directory: no calendar.key, no PC daemon, no desktop console connected
            cal = CalendarSync(Path(tmp))
            hub.state_dict.pop("_pc_last_seen_mono", None)
            hub.state_dict["connected_pc"] = False
            hub.state_dict["window_title"] = ""
            reset_kiosk_to_standby(hub.core, hub.state_dict)

            stderr_buf = io.StringIO()
            stdout_buf = io.StringIO()
            t0 = time.monotonic()
            with contextlib.redirect_stderr(stderr_buf), contextlib.redirect_stdout(stdout_buf):
                server, port = hub.start_http_server(0, calendar=cal)
                self.addCleanup(server.server_close)
                self.addCleanup(server.shutdown)
                base_url = f"http://127.0.0.1:{port}"

                # Core board endpoints serve cleanly without PC
                with urllib.request.urlopen(f"{base_url}/api/status", timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    status_body = json.loads(resp.read().decode("utf-8"))
                with urllib.request.urlopen(f"{base_url}/api/timeline", timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    timeline_body = json.loads(resp.read().decode("utf-8"))
                with urllib.request.urlopen(f"{base_url}/index.html", timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                    html_text = resp.read().decode("utf-8")

                # Simulate telemetry loop housekeeping ticks with PC absent
                for _ in range(3):
                    expire_kiosk_card(hub.core, hub.state_dict)
                    refresh_connected_pc(hub.state_dict, calendar=cal)
                    hub.director.tick(calendar_events=timeline_body["events"], pc_connected=bool(hub.state_dict["connected_pc"]))

            elapsed_s = time.monotonic() - t0
            self.assertLess(elapsed_s, 4.0, "Standalone board startup/checks must not block waiting for PC")

            st = status_body["state"]
            self.assertFalse(st["connected_pc"])
            self.assertEqual(st["action_type"], "standby")
            self.assertEqual(st["status_banner"], "STANDBY")
            self.assertIsNone(st["approval_id"])
            self.assertIsNone(st["proposal_id"])
            self.assertEqual(st["window_title"], "")

            self.assertFalse(timeline_body["configured"])
            self.assertFalse(timeline_body["online"])
            self.assertEqual(timeline_body["events"], [])

            # 7-inch UI exposes crisp approve / snooze / reject actions
            self.assertIn('data-decision="approve"', html_text)
            self.assertIn('data-decision="snooze"', html_text)
            self.assertIn('data-decision="reject"', html_text)

            combined_logs = stdout_buf.getvalue() + stderr_buf.getvalue()
            self.assertNotIn("Traceback", combined_logs)
            self.assertNotIn("ConnectionRefusedError", combined_logs)

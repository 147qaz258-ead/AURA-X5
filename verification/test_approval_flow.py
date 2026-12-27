"""Exercise the real kiosk and host state machines without performing desktop actions."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from firmware import hdmi_server as hub
from host.proactive_engine import ProactiveAgentEngine, ProactiveProposal


class ApprovalFlowTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.engine = ProactiveAgentEngine(log_path=Path(folder.name) / "events.jsonl")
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

    def test_host_rejects_missing_stale_replayed_and_rejected_ids(self):
        for decision in ("approve", "reject"):
            proposal = ProactiveProposal("id", "标题", "内容", "copy_clipboard", "frame", "test", 0,
                                         clipboard_text="local")
            self.engine.pending = {proposal.proposal_id: proposal}
            decide = self.engine.handle_physical_decision
            self.assertFalse(decide("approve")["verified"])
            self.assertFalse(decide("approve", "other")["verified"])
            self.assertFalse(decide("invalid", "id")["verified"])
            result = decide(decision, "id")
            self.assertTrue(result["verified"])
            self.assertEqual(result.get("clipboard_text"), "local" if decision == "approve" else None)
            self.assertFalse(decide("approve", "id")["verified"])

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

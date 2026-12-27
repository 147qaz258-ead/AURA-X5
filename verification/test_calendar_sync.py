import io
import datetime as dt
import json
from pathlib import Path
import secrets
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from PIL import Image

from firmware.calendar_sync import ACK_AAD, SNAPSHOT_AAD, CalendarSync
from firmware.hdmi_server import start_http_server
from firmware import hdmi_server
from firmware.character_director import CharacterDirector, upcoming_events
from firmware.proposal_rpc import REQUEST, REPLY
from services.voice.agent_bridge import AgentRouter, HubContextClient
from firmware.screen_ocr import REQUEST_AAD, REPLY_AAD, ScreenOCRProcessor


class FakeOCRReviewer:
    def __init__(self, ready=True):
        self.ocr_ready = ready
        self.frame_shape = None

    def extract_text_lines(self, frame):
        self.frame_shape = tuple(frame.shape)
        return ["紫杉计划", "周二上午十点复盘"], 3.5


class CalendarSyncTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        key = AESGCM.generate_key(bit_length=256)
        self.cipher = AESGCM(key)
        (self.directory / "calendar.key").write_text(key.hex(), encoding="ascii")
        self.calendar = CalendarSync(self.directory)
        self.sent_at = int(time.time() * 1000)
        self.appointment = {
            "id": "timeline-id", "date": "2026-12-12", "start_time": "15:00",
            "end_time": None, "title": "项目评审", "project": None,
        }

    def envelope(self, events, challenge=None, **extra):
        self.sent_at += 1
        encoded = json.dumps({
            "challenge": challenge or self.calendar.challenge,
            "sent_at": self.sent_at,
            **({"events": events} if events is not None else {}),
            **extra,
        }, ensure_ascii=False).encode()
        nonce = secrets.token_bytes(12)
        return nonce + self.cipher.encrypt(nonce, encoded, SNAPSHOT_AAD)

    def test_heartbeat_needs_exact_snapshot_and_never_replaces_offline_data(self):
        first = self.envelope([self.appointment])
        base = first[:12].hex()
        self.calendar.accept(first)
        self.calendar.last_seen -= 30
        self.assertFalse(self.calendar.status()["online"])
        for invalid in (self.envelope(None, base="bad"), self.envelope([], base=base),
                        self.envelope([self.appointment] * 2),
                        self.envelope([{**self.appointment, "date": "2026-02-30"}])):
            with self.assertRaises(ValueError):
                self.calendar.accept(invalid)
        self.assertFalse(self.calendar.status()["online"])
        heartbeat = self.envelope(None, base=base)
        reply = self.calendar.accept(heartbeat)
        self.assertEqual(self.cipher.decrypt(reply[:12], reply[12:], ACK_AAD), heartbeat[:12])
        self.assertTrue(self.calendar.status()["online"])
        self.assertEqual(self.calendar.cache.read_bytes(), first)
        with self.assertRaises(ValueError):
            self.calendar.accept(heartbeat)
        restored = CalendarSync(self.directory)
        with self.assertRaises(ValueError):
            restored.accept(self.envelope(None, challenge=restored.challenge, base=base))
        self.calendar.accept(self.envelope([]))
        with self.assertRaises(ValueError):
            self.calendar.accept(self.envelope(None, base=base))
        self.assertEqual(self.calendar.status()["events"], [])

    def test_calendar_voice_distinguishes_offline_empty_unavailable_and_private(self):
        server, port = start_http_server(0, calendar=self.calendar)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        router = AgentRouter.__new__(AgentRouter)
        router.hub = HubContextClient(f"http://127.0.0.1:{port}")
        def ask():
            return router._try_tool_intent("今天有什么安排").text
        self.assertIn("首次同步", ask())
        self.calendar.accept(self.envelope([]))
        self.assertIn("没有安排", ask())
        today = dt.date.today().isoformat()
        self.calendar.accept(self.envelope([{**self.appointment, "date": today}]))
        self.calendar.last_seen -= 30
        self.assertIn("离线", ask())
        self.assertIn("项目评审", ask())
        self.assertFalse(self.calendar.status()["stale"])
        self.calendar.last_synced -= 3600
        self.assertTrue(self.calendar.status()["stale"])
        self.assertIn("过期", ask())
        with patch.dict(hdmi_server.state_dict, privacy_shield=True):
            self.assertIn("隐私", ask())
            self.assertEqual(router.hub.get_calendar()["events"], [])
        with patch.object(router.hub, "_get_json", side_effect=TimeoutError):
            self.assertIn("无法读取", ask())

    def test_proposal_channel_is_authenticated_replay_safe_and_private(self):
        server, port = start_http_server(0, calendar=self.calendar)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{port}/api/proactive"
        def send(nonce, challenge, op="observe"):
            body = json.dumps({
                "challenge": challenge,
                "op": op,
                "sent_at": self.sent_at,
                "args": {
                    "window_title": "内部评审",
                    "text_excerpt": "今天 15:30 评审",
                    "structured_proposal": {
                        "title": "内部评审",
                        "summary": "今天 15:30 评审",
                        "action_type": "create_calendar_event",
                        "action_label": "写入日历",
                        "action_payload": {"title": "内部评审", "start_at": "2026-12-27T15:30:00+08:00"},
                    },
                },
            }).encode()
            envelope = nonce + self.cipher.encrypt(nonce, body, REQUEST)
            with urlopen(Request(url, data=envelope, headers={"Content-Type": "application/octet-stream"})) as res:
                reply = res.read()
            data = self.cipher.decrypt(reply[:12], reply[12:], REPLY)
            self.assertEqual(data[:12], nonce)
            return json.loads(data[12:])

        nonce = secrets.token_bytes(12)
        self.assertTrue(send(nonce, self.calendar.challenge)["ok"])
        with self.assertRaises(HTTPError) as replay:
            send(nonce, self.calendar.challenge)
        self.assertEqual(replay.exception.code, 400)
        with self.assertRaises(HTTPError):
            send(secrets.token_bytes(12), "old-session")
        with patch.dict(hdmi_server.state_dict, privacy_shield=True):
            self.assertFalse(send(secrets.token_bytes(12), self.calendar.challenge, "list")["ok"])
        self.assertNotIn("内部评审".encode(), (self.directory / "proposals.enc").read_bytes())
        self.assertEqual(len(send(secrets.token_bytes(12), self.calendar.challenge, "list")["proposals"]), 1)

    def test_reminders_use_synced_id_and_local_time_even_across_midnight(self):
        now = dt.datetime(2026, 12, 11, 23, 58)
        event = {**self.appointment, "start_time": "00:03"}
        self.calendar.accept(self.envelope([event]))
        events = self.calendar.status()["events"]
        self.assertEqual(upcoming_events(events, now, 10), [(5, event)])
        director = CharacterDirector(voice_client=Mock())
        director.voice_info["online"] = True
        with patch("firmware.character_director.datetime.datetime", wraps=dt.datetime) as clock:
            clock.now.return_value = now
            sig = director.tick(calendar_events=events)
            self.assertEqual(sig["type"], "sensor_signal")
            self.assertEqual(sig["signal"], "upcoming_calendar_event")
            self.assertEqual(sig["facts"]["minutes_until"], 5.0)
            self.assertNotIn(event["title"], str(director.snapshot()))
            self.assertIsNone(director.tick(calendar_events=[{**event, "title": "改名"}]))
            self.assertIsNotNone(director.tick(calendar_events=[{**event, "id": "second"}]))
            self.assertIsNotNone(director.tick(calendar_events=[{**event, "start_time": "00:06"}]))

    def test_create_reschedule_cancel_and_restore_offline(self):
        original = self.envelope([self.appointment])
        reply = self.calendar.accept(original)
        self.assertEqual(self.cipher.decrypt(reply[:12], reply[12:], ACK_AAD), original[:12])
        self.assertTrue(self.calendar.status()["online"])
        self.assertEqual(self.calendar.status()["events"], [self.appointment])

        moved = {**self.appointment, "date": "2026-12-13", "start_time": "16:00"}
        self.calendar.accept(self.envelope([moved]))
        self.assertEqual(self.calendar.status()["events"], [moved])
        with self.assertRaises(ValueError):
            self.calendar.accept(original)

        restored = CalendarSync(self.directory)
        self.assertEqual(restored.status()["events"], [moved])
        self.assertIsNotNone(restored.status()["last_synced"])
        self.assertFalse(restored.status()["online"])
        with self.assertRaises(ValueError):
            restored.accept(self.envelope([self.appointment]))
        restored.accept(self.envelope([], challenge=restored.challenge))
        self.assertEqual(CalendarSync(self.directory).status()["events"], [])
        self.assertNotIn("项目评审".encode(), restored.cache.read_bytes())

    def test_http_calendar_is_local_and_invalid_payload_leaves_cache_intact(self):
        from unittest.mock import patch

        with patch.dict("os.environ", {"AURA_CALENDAR_DIR": str(self.directory)}):
            server, port = start_http_server(0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        addr = f"http://127.0.0.1:{port}/api/timeline"
        with urlopen(f"{addr}?challenge=1") as response:
            challenge = response.read().decode("ascii")
        request = Request(addr, data=self.envelope([self.appointment], challenge),
                          headers={"Content-Type": "application/octet-stream"})
        with urlopen(request) as response:
            self.assertEqual(response.status, 200)
        with urlopen(addr) as response:
            self.assertEqual(json.load(response)["events"], [self.appointment])
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertIsNone(response.headers["Access-Control-Allow-Origin"])
        for headers in ({"Host": "foreign.example"}, {"Origin": "http://foreign.example"}):
            with self.assertRaises(HTTPError) as denial:
                urlopen(Request(addr, headers=headers))
            self.assertEqual(denial.exception.code, 403)
        with self.assertRaises(HTTPError) as denial:
            urlopen(request)
        self.assertEqual(denial.exception.code, 400)
        with urlopen(addr) as response:
            self.assertEqual(json.load(response)["events"], [self.appointment])


    def test_http_screen_ocr_runs_on_rdk_and_returns_request_bound_encrypted_text(self):
        from unittest.mock import patch

        reviewer = FakeOCRReviewer()
        processor = ScreenOCRProcessor()
        with patch.dict("os.environ", {"AURA_CALENDAR_DIR": str(self.directory)}):
            with patch("firmware.hdmi_server.ocr_reviewer", reviewer):
                with patch("firmware.hdmi_server.screen_ocr_processor", processor):
                    server, port = start_http_server(0)
                    self.addCleanup(server.server_close)
                    self.addCleanup(server.shutdown)

                    image = Image.new("RGB", (80, 40), "white")
                    encoded = io.BytesIO()
                    image.save(encoded, format="PNG")
                    request_nonce = secrets.token_bytes(12)
                    payload = int(time.time() * 1000).to_bytes(8, "big", signed=True) + encoded.getvalue()
                    envelope = request_nonce + self.cipher.encrypt(request_nonce, payload, REQUEST_AAD)
                    url = f"http://127.0.0.1:{port}/api/screen-ocr"
                    with urlopen(Request(url, data=envelope, headers={"Content-Type": "application/octet-stream"})) as response:
                        self.assertEqual(response.status, 200)
                        self.assertEqual(response.headers["Cache-Control"], "no-store")
                        reply = response.read()
                    plaintext = self.cipher.decrypt(reply[:12], reply[12:], REPLY_AAD)
                    self.assertEqual(plaintext[:12], request_nonce)
                    self.assertEqual(json.loads(plaintext[12:]), ["紫杉计划", "周二上午十点复盘"])
                    self.assertEqual(reviewer.frame_shape, (40, 80, 3))

                    with self.assertRaises(HTTPError) as replay:
                        urlopen(Request(url, data=envelope, headers={"Content-Type": "application/octet-stream"}))
                    self.assertEqual(replay.exception.code, 400)

    def test_http_screen_ocr_rejects_stale_frames_and_reports_missing_rdk_ocr(self):
        from unittest.mock import patch

        reviewer = FakeOCRReviewer()
        with patch.dict("os.environ", {"AURA_CALENDAR_DIR": str(self.directory)}):
            with patch("firmware.hdmi_server.ocr_reviewer", reviewer):
                with patch("firmware.hdmi_server.screen_ocr_processor", ScreenOCRProcessor()):
                    server, port = start_http_server(0)
                    self.addCleanup(server.server_close)
                    self.addCleanup(server.shutdown)

                    image = Image.new("RGB", (80, 40), "white")
                    encoded = io.BytesIO()
                    image.save(encoded, format="PNG")
                    url = f"http://127.0.0.1:{port}/api/screen-ocr"
                    wrong_nonce = secrets.token_bytes(12)
                    wrong_key = AESGCM(secrets.token_bytes(32))
                    fresh_payload = int(time.time() * 1000).to_bytes(8, "big", signed=True) + encoded.getvalue()
                    wrong_envelope = wrong_nonce + wrong_key.encrypt(wrong_nonce, fresh_payload, REQUEST_AAD)
                    with self.assertRaises(HTTPError) as unauthorized:
                        urlopen(Request(url, data=wrong_envelope, headers={"Content-Type": "application/octet-stream"}))
                    self.assertEqual(unauthorized.exception.code, 400)

                    stale_nonce = secrets.token_bytes(12)
                    stale = int(time.time() * 1000) - 121_000
                    stale_payload = stale.to_bytes(8, "big", signed=True) + encoded.getvalue()
                    stale_envelope = stale_nonce + self.cipher.encrypt(stale_nonce, stale_payload, REQUEST_AAD)
                    with self.assertRaises(HTTPError) as expired:
                        urlopen(Request(url, data=stale_envelope, headers={"Content-Type": "application/octet-stream"}))
                    self.assertEqual(expired.exception.code, 400)

                    reviewer.ocr_ready = False
                    nonce = secrets.token_bytes(12)
                    payload = int(time.time() * 1000).to_bytes(8, "big", signed=True) + encoded.getvalue()
                    envelope = nonce + self.cipher.encrypt(nonce, payload, REQUEST_AAD)
                    with self.assertRaises(HTTPError) as unavailable:
                        urlopen(Request(url, data=envelope, headers={"Content-Type": "application/octet-stream"}))
                    self.assertEqual(unavailable.exception.code, 503)

if __name__ == "__main__":
    unittest.main()

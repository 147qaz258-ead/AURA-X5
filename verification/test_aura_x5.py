"""AURA-X5 End-to-End Verification Suite (Contract, Firmware Logic, Host Diff, CAD Fit)."""
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from firmware.hal_devices import parse_ld2410c_frame
from firmware.agent_core import ActionProposal, ProposalState, SafetyGatedAgentCore
from firmware.sensors_full import sht40_crc8, ws2812_color_for_state
from firmware.display_ui import hit_test_touch
from firmware.hid_actions import macro_ctrl_s, macro_win_l, release_report
from host.pc_daemon import ScreenChangeDetector, FrameEvent
from host.proactive_engine import ProactiveAgentEngine


class TestAuraX5System(unittest.TestCase):
    def test_interfaces_contract_present_and_conflict_free(self):
        cfg = json.loads((ROOT / "interfaces.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["project"], "AURA-X5")
        self.assertEqual(cfg["display_module"]["resolution"], {"width": 480, "height": 320})
        # Verify zero 40-pin conflicts across all subsystems
        used_pins = {}
        pin_map = cfg["pin_map_40pin"]
        for group_name, group in pin_map.items():
            for k, v in group.items():
                if k.endswith("_pin") and isinstance(v, int):
                    self.assertNotIn(v, used_pins, f"Pin {v} conflict between {group_name}.{k} and {used_pins.get(v)}")
                    used_pins[v] = f"{group_name}.{k}"

    def test_ld2410c_radar_frame_parser(self):
        # Construct valid 23-byte HLK-LD2410C normal frame
        body = bytearray(13)
        body[0] = 0x02  # normal data
        body[1] = 0xAA  # head
        body[2] = 0x03  # moving + stationary
        struct.pack_into("<H", body, 3, 85)   # moving dist 85cm
        body[5] = 90                           # moving energy
        struct.pack_into("<H", body, 6, 80)   # static dist 80cm
        body[8] = 95                           # static energy
        struct.pack_into("<H", body, 9, 82)   # detect dist 82cm
        frame = b"\xf4\xf3\xf2\xf1" + struct.pack("<H", len(body)) + bytes(body) + b"\x55\x00\xf8\xf7\xf6\xf5"
        reading = parse_ld2410c_frame(frame)
        self.assertIsNotNone(reading)
        self.assertTrue(reading.user_present)
        self.assertEqual(reading.moving_dist_cm, 85)
        self.assertEqual(reading.static_dist_cm, 80)

    def test_safety_gated_hid_approval_and_kill_switch(self):
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            hid_path = tf.name
        core = SafetyGatedAgentCore(hid_kb_path=hid_path)
        prop = ActionProposal(
            proposal_id="p1",
            title="Auto-format log",
            summary="Press Ctrl+S",
            hid_actions=[{"report": [0x01, 0, 0x16, 0, 0, 0, 0, 0]}],
            evidence_frame_id="frame-000001",
        )
        core.submit_proposal(prop)
        # Software/non-physical approval must be rejected
        with self.assertRaises(PermissionError):
            core.approve_current("remote_api")
        # Physical touch approval succeeds and writes 8-byte HID report + release
        executed = core.approve_current("xpt2046_touch")
        self.assertEqual(executed.state, ProposalState.EXECUTED)
        raw = Path(hid_path).read_bytes()
        self.assertEqual(len(raw), 16)
        self.assertEqual(raw[:8], bytes([0x01, 0, 0x16, 0, 0, 0, 0, 0]))
        self.assertEqual(raw[8:], b"\x00" * 8)

        # Kill-Switch aborts pending proposals and latches
        prop2 = ActionProposal("p2", "Next", "Test", [], "frame-000002")
        core.submit_proposal(prop2)
        aborted = core.trigger_kill_switch()
        self.assertEqual(aborted, 1)
        self.assertEqual(prop2.state, ProposalState.ABORTED_BY_KILL_SWITCH)
        with self.assertRaises(RuntimeError):
            core.approve_current("ec11_press")

    def test_pc_screen_change_detector(self):
        det = ScreenChangeDetector(diff_threshold=0.05)
        f1 = np.zeros((100, 100, 3), dtype=np.uint8)
        ev1 = det.process_frame(f1)
        self.assertIsNotNone(ev1)
        # Identical frame should be filtered out
        self.assertIsNone(det.process_frame(f1.copy()))
        # Significant change (>5%) should trigger
        f2 = f1.copy()
        f2[:20, :50] = 255
        ev2 = det.process_frame(f2)
        self.assertIsNotNone(ev2)
        self.assertGreater(ev2.diff_ratio, 0.05)

    def test_mechanical_stls_watertight(self):
        fit = json.loads((ROOT / "mechanical" / "fit_check.json").read_text(encoding="utf-8"))
        for part_name in ("base_shell", "front_console_flat", "encoder_knob"):
            self.assertTrue(fit[part_name]["watertight"], f"{part_name} is not watertight")

    def test_sensors_crc_and_ws2812_mapping(self):
        # Sensirion SHT4x datasheet example: 0xBE 0xEF -> CRC 0x92
        self.assertEqual(sht40_crc8(b"\xBE\xEF"), 0x92)
        self.assertEqual(ws2812_color_for_state("STANDBY", privacy_cut=True), (180, 20, 20))
        self.assertEqual(ws2812_color_for_state("APPROVED", privacy_cut=False), (20, 200, 80))

    def test_multipage_touch_and_proactive_engine(self):
        self.assertEqual(hit_test_touch(260, 20, "AGENT"), "page_HOME")
        self.assertEqual(hit_test_touch(340, 20, "HOME"), "page_SENSORS")
        self.assertEqual(hit_test_touch(120, 270, "AGENT"), "approve")
        with tempfile.TemporaryDirectory() as td:
            eng = ProactiveAgentEngine(log_path=Path(td) / "events.jsonl", dedup_cooldown_sec=60.0)
            ev = FrameEvent("frame-000001", 100.0, "abc12345", 0.12, 1920, 1080)
            prop = eng.evaluate_context(ev, "Visual Studio Code", now_ts=1000.0)
            self.assertIsNotNone(prop)
            self.assertEqual(prop.action_type, "hid_ctrl_s")
            # Same window + action within 60s cooldown must be deduplicated
            self.assertIsNone(eng.evaluate_context(ev, "Visual Studio Code", now_ts=1020.0))
            # Sensitive password window must be blocked
            self.assertIsNone(eng.evaluate_context(ev, "1Password - Vault", now_ts=1100.0))
            res = eng.handle_physical_decision("approve", prop.proposal_id)
            self.assertTrue(res["verified"])
            ev_after = FrameEvent("frame-000002", 105.0, "def67890", 0.08, 1920, 1080)
            post = eng.verify_post_action(prop.proposal_id, ev.sha256, ev_after)
            self.assertTrue(post["post_action_verified"])

    def test_v3_7inch_console_stls_watertight(self):
        fit_v3 = ROOT / "mechanical" / "v3" / "fit_check_v3.json"
        self.assertTrue(fit_v3.exists(), "Missing V3 7.0-inch CAD fit_check_v3.json")
        data = json.loads(fit_v3.read_text(encoding="utf-8"))
        for part_name in ("v3_console_body", "v3_front_bezel", "v3_rear_service_cover", "v3_encoder_knob"):
            self.assertTrue(data[part_name]["watertight"], f"{part_name} is not watertight")

    def test_hid_macro_reports(self):
        ctrl_s = macro_ctrl_s()
        self.assertEqual(bytes(ctrl_s[0]["report"]), bytes([0x01, 0x00, 0x16, 0, 0, 0, 0, 0]))
        win_l = macro_win_l()
        self.assertEqual(bytes(win_l[0]["report"]), bytes([0x08, 0x00, 0x0F, 0, 0, 0, 0, 0]))
        self.assertEqual(release_report(), b"\x00" * 8)

    def test_hdmi_v2_ui_offline_self_contained(self):
        ui = ROOT / "ui_web"
        html = (ui / "index.html").read_text(encoding="utf-8")
        scenes = (ui / "scenes.js").read_text(encoding="utf-8")
        self.assertIn('id="stage"', html)
        self.assertIn('id="month-days"', html)
        self.assertIn('src="scenes.js?', html)
        self.assertIn(":8765", scenes)
        for source in ("index.html", "scenes.css", "scenes.js", "calendar.js"):
            content = (ui / source).read_text(encoding="utf-8")
            self.assertNotIn("https://", content)
            self.assertNotIn("http://", content)
        for persona in ("chatgpt", "deepseek", "gemini"):
            self.assertTrue((ui / "assets" / "pets" / persona / "walking.webp").is_file())
            self.assertTrue((ui / "assets" / "pets" / persona / "pulling.webp").is_file())
        import firmware.hdmi_server as hs  # noqa: F401
        self.assertEqual(hs.state_dict["status_banner"], "STANDBY")

    def test_ros2_contracts_and_sensor_sync(self):
        sys.path.insert(0, str(ROOT / "ros2_ws" / "src" / "aura_x5_ros"))
        from aura_x5_ros.contracts import (
            SERVICE_RESET_KILL_LATCH,
            TOPIC_BPU_METRICS,
            TOPIC_HID_COMMAND,
            TOPIC_KILL_SWITCH,
            TOPIC_PERCEPTION_RESULT,
            evaluate_sensor_sync,
            resolve_firmware_path,
        )
        self.assertEqual(TOPIC_PERCEPTION_RESULT, "/aura/perception_result")
        self.assertEqual(TOPIC_BPU_METRICS, "/aura/bpu_metrics")
        self.assertEqual(TOPIC_KILL_SWITCH, "/aura/kill_switch")
        self.assertEqual(TOPIC_HID_COMMAND, "/aura/hid_command")
        self.assertEqual(SERVICE_RESET_KILL_LATCH, "/aura/reset_kill_latch")
        self.assertIsNotNone(resolve_firmware_path())

        now = 1_700_000_000_000_000_000
        ok_sync = evaluate_sensor_sync(now - 50_000_000, now - 100_000_000, max_skew_ms=500.0, now_timestamp_ns=now)
        self.assertTrue(ok_sync.in_sync)
        self.assertFalse(ok_sync.stale)
        bad_sync = evaluate_sensor_sync(now - 100_000_000, now - 900_000_000, max_skew_ms=500.0, now_timestamp_ns=now)
        self.assertFalse(bad_sync.in_sync)

    def test_kill_latch_reset_and_hdmi_confirm(self):
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            hid_path = tf.name
        core = SafetyGatedAgentCore(hid_kb_path=hid_path)
        core.trigger_kill_switch()
        self.assertTrue(core.kill_latched)
        core.reset_kill_latch()
        self.assertFalse(core.kill_latched)
        prop = ActionProposal("p3", "HDMI Confirm", "Save", [{"report": [0x01, 0, 0x16, 0, 0, 0, 0, 0]}], "f-3")
        core.submit_proposal(prop)
        done = core.approve_current("hdmi_local_confirm")
        self.assertEqual(done.state, ProposalState.EXECUTED)

    def test_concurrent_bpu_benchmark_summary_and_markdown(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import benchmark_bpu_concurrent as bench
        summary = bench.summarize_benchmark(
            model_name="mobilenetv2_224x224_nv12",
            runtime_desc="hbm_runtime",
            input_shape=[1, 3, 224, 224],
            latencies_ms=[10.0, 12.0, 11.0, 15.0],
            elapsed_sec=2.0,
            concurrent_cycles=40,
            cpu_samples_pct=[28.0, 32.0],
            temp_samples_c=[46.0, 51.5],
        )
        self.assertEqual(summary["fps"], 2.0)
        self.assertEqual(summary["soc_temp_max_c"], 51.5)
        row = bench.format_markdown_row(summary)
        self.assertIn("mobilenetv2_224x224_nv12", row)
        self.assertIn("2.0 FPS", row)

    def test_no_hardcoded_ssh_passwords_in_scripts(self):
        for py_file in (ROOT / "scripts").glob("*.py"):
            content = py_file.read_text(encoding="utf-8")
            self.assertNotIn('"root", "root"', content, f"Hardcoded password found in {py_file.name}")

    def test_winter_challenge_deliverables_present(self):
        required = [
            "README.md",
            "LICENSE",
            "ROADMAP.md",
            "models/README.md",
            "docs/STAGE1_IGNITE.md",
            "docs/PROPOSAL.md",
            "docs/ARCHITECTURE.md",
            "docs/ENGINEERING_PLAN.md",
            "docs/BENCHMARKS_AND_SAFETY.md",
            "docs/ADVOCATOR_CONTENT_PLAN.md",
            "showcase_pr/ParticipantName-Project-AURA-X5.md",
            "ros2_ws/src/aura_x5_ros/package.xml",
            "ros2_ws/src/aura_x5_ros/setup.py",
            "ros2_ws/src/aura_x5_ros/launch/aura_x5.launch.py",
            "ros2_ws/src/aura_x5_ros/config/aura_x5_params.yaml",
        ]
        for rel in required:
            self.assertTrue((ROOT / rel).exists(), f"Missing challenge deliverable: {rel}")

    def test_rdk_perception_service_strict_bpu_and_tiling(self):
        svc_root = ROOT / "services" / "rdk-perception"
        sys.path.insert(0, str(svc_root))
        from app.bpu_engine import plan_tiles
        from app.main import PerceptionServiceCore, handle_frame_request
        import hashlib
        import io
        from PIL import Image

        tiles = plan_tiles(2560, 1440, tile_size=640, stride=512)
        self.assertGreaterEqual(len(tiles), 12)
        buf = io.BytesIO()
        Image.new("RGB", (320, 240), (20, 40, 80)).save(buf, format="JPEG")
        jpg = buf.getvalue()
        core = PerceptionServiceCore(model_path=Path("/nonexistent/model.bin"))
        code422, _ = handle_frame_request(core, jpg, "f-422", "0" * 64)
        self.assertEqual(code422, 422)
        sha = hashlib.sha256(jpg).hexdigest()
        code503, body503 = handle_frame_request(core, jpg, "f-503", sha)
        self.assertEqual(code503, 503)
        self.assertEqual(body503["error_code"], "BPU_UNAVAILABLE")

    def test_v4_turntable_stls_watertight(self):
        fit_v4 = ROOT / "mechanical" / "v4" / "fit_check_v4.json"
        self.assertTrue(fit_v4.exists(), "Missing V4 turntable fit_check_v4.json")
        data = json.loads(fit_v4.read_text(encoding="utf-8"))
        for part_name in (
            "v4_turntable_base",
            "v4_swivel_adapter",
            "v4_console_body",
            "v4_front_bezel",
            "v4_rear_service_cover",
            "v4_encoder_knob",
        ):
            self.assertTrue(data[part_name]["watertight"], f"{part_name} is not watertight")

    def test_turntable_controller_safety_limits_and_protocol(self):
        from firmware.turntable_controller import TurntableController, clamp_turntable_angle
        ino_path = ROOT / "firmware" / "arduino_turntable" / "arduino_turntable.ino"
        self.assertTrue(ino_path.exists())
        ino_txt = ino_path.read_text(encoding="utf-8")
        self.assertIn("Servo turntableServo;", ino_txt)
        self.assertIn("MIN_SAFE_ANGLE = 30", ino_txt)
        self.assertEqual(clamp_turntable_angle(0), 30)
        self.assertEqual(clamp_turntable_angle(180), 150)

        sent = []
        ctrl = TurntableController(writer=lambda s: sent.append(s))
        self.assertTrue(ctrl.is_connected)
        self.assertEqual(ctrl.set_angle(10), 30)
        ctrl.nod_notice()
        ctrl.turn_away_privacy()
        ctrl.face_user()
        self.assertEqual(sent, ["ANGLE:30\n", "NOD\n", "PRIVACY\n", "HOME\n"])

    def test_v5_serviceable_console_stls_watertight(self):
        fit_v5 = ROOT / "mechanical" / "v5" / "fit_check_v5.json"
        self.assertTrue(fit_v5.exists(), "Missing V5 serviceable CAD fit_check_v5.json")
        data = json.loads(fit_v5.read_text(encoding="utf-8"))
        for part_name in (
            "v5_turntable_base",
            "v5_swivel_adapter",
            "v5_console_body",
            "v5_front_bezel",
            "v5_rear_door",
        ):
            self.assertTrue(data[part_name]["watertight"], f"{part_name} is not watertight")

    def test_vlm_vision_privacy_firewall_and_json_contract(self):
        from host.vlm_vision import VLMVisionClient, is_sensitive_window

        called = []

        def fake_transport(url, headers, payload, timeout):
            called.append((url, headers, payload))
            return {
                "choices": [{
                    "message": {
                        "content": '```json\n{"scene":"debugging","title":"发现构建报错","summary":"缺少 numpy 依赖","memory_note":"Python 环境缺少 numpy","proactive_action":{"action_type":"copy_clipboard","label":"复制命令","clipboard_text":"pip install numpy"},"pet_mood":"thinking","dispatch_to_dsh":true,"dsh_task_prompt":"检查依赖并修复"}\n```'
                    }
                }]
            }

        client = VLMVisionClient(api_key="test-key-only", transport=fake_transport)
        # Sensitive window must be blocked locally with ZERO external API calls
        self.assertTrue(is_sensitive_window("1Password - Vault"))
        blocked = client.analyze_screen("1Password - Vault", image_b64="ZmFrZQ==")
        self.assertTrue(blocked.privacy_blocked)
        self.assertEqual(blocked.pet_mood, "privacy")
        self.assertEqual(len(called), 0)

        # Normal window calls VLM and parses fenced JSON cleanly
        res = client.analyze_screen("VSCode - main.py", image_b64="ZmFrZQ==", diff_ratio=0.12)
        self.assertFalse(res.privacy_blocked)
        self.assertEqual(res.scene, "debugging")
        self.assertEqual(res.proactive_action.action_type, "copy_clipboard")
        self.assertEqual(res.proactive_action.clipboard_text, "pip install numpy")
        self.assertTrue(res.dispatch_to_dsh)
        self.assertEqual(len(called), 1)
        self.assertEqual(called[0][2]["model"], "glm-4v-flash")

    def test_memory_store_sqlite_and_daily_markdown(self):
        from host.memory_store import MemoryStore

        with tempfile.TemporaryDirectory() as td:
            store = MemoryStore(Path(td))
            rec = store.add_memory(
                scene="coding",
                window_title="VSCode - aura_x5",
                agent="编程助手",
                title="完成 VLM 读图模块",
                summary="接入智谱 glm-4v-flash 并启用隐私防火墙",
                memory_note="完成 Phase 1 视觉模块",
                tags="phase1,vlm",
            )
            self.assertGreater(rec.id, 0)
            hits = store.search(query="智谱", scene="coding")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0].title, "完成 VLM 读图模块")
            md = store.get_daily_markdown(rec.date_str)
            self.assertIn("完成 VLM 读图模块", md)
            st = store.stats()
            self.assertEqual(st["total"], 1)

    def test_phase3_pose_clip_voice_and_llm_router(self):
        from firmware.bpu_pose_clip import CLIPMemoryIndex, PoseTracker
        from firmware.local_llm_router import HobotLlamaClient, IntentRouter
        from firmware.voice_engine import parse_sensevoice_output

        # 1. PoseTracker: head tracking, slouch alert, wave gesture
        tracker = PoseTracker(slouch_alert_sec=10.0)
        kps_slouch_wave = [[0.0, 0.0, 0.0]] * 17
        kps_slouch_wave[0] = [500.0, 245.0, 0.9]   # nose right & close to shoulder y=250
        kps_slouch_wave[5] = [440.0, 250.0, 0.9]   # left shoulder
        kps_slouch_wave[6] = [560.0, 250.0, 0.9]   # right shoulder
        kps_slouch_wave[10] = [560.0, 180.0, 0.9]  # right wrist raised above shoulder
        obs1 = tracker.analyze_keypoints(kps_slouch_wave, 640, 480, now_ts=100.0)
        self.assertTrue(obs1.person_detected)
        self.assertTrue(obs1.slouching)
        self.assertTrue(obs1.waving)
        self.assertFalse(obs1.posture_alert)
        self.assertGreaterEqual(obs1.suggested_turntable_deg, 30)
        self.assertLessEqual(obs1.suggested_turntable_deg, 150)
        obs2 = tracker.analyze_keypoints(kps_slouch_wave, 640, 480, now_ts=112.0)
        self.assertTrue(obs2.posture_alert)

        # 2. CLIP 512-dim vector retrieval
        idx = CLIPMemoryIndex(dim=4)
        idx.add_embedding("m1", [1.0, 0.0, 0.0, 0.0], label="coding")
        idx.add_embedding("m2", [0.0, 1.0, 0.0, 0.0], label="reading")
        hits = idx.search_by_vector([0.9, 0.1, 0.0, 0.0], top_k=1)
        self.assertEqual(hits[0].item_id, "m1")

        # 3. SenseVoice emotion parsing
        vt = parse_sensevoice_output("<|zh|><|HAPPY|><|Speech|>今天代码一次通过啦")
        self.assertEqual(vt.language, "zh")
        self.assertEqual(vt.emotion, "happy")
        self.assertEqual(vt.pet_mood, "happy")
        self.assertEqual(vt.clean_text, "今天代码一次通过啦")

        # 4. Local LLM router & client
        router = IntentRouter()
        self.assertEqual(router.route("帮我记一下密码").target, "local_privacy")
        self.assertEqual(router.route("帮我修复代码报错并跑测试").target, "cloud_dsh")
        self.assertEqual(router.route("早安呀小鲸鱼").target, "local_fast")

        llm = HobotLlamaClient(transport=lambda u, h, p, t: {"choices": [{"message": {"content": "早安主人！"}}]})
        self.assertEqual(llm.chat("早安"), "早安主人！")

    def test_dsh_providers_and_rdk_bridge_no_hardcoded_keys(self):
        repo_root = ROOT.parent
        providers_yml = (repo_root / "apps" / "dsh-profile" / "providers.patch.yml").read_text(encoding="utf-8")
        self.assertIn("zhipu:", providers_yml)
        self.assertIn("apiKeyEnv: ZHIPU_API_KEY", providers_yml)
        self.assertIn("glm-4v-flash", providers_yml)

        bridge_dir = repo_root / "plugins" / "aura-rdk-bridge"
        for fname in ("package.json", "cordis.patch.yml", "index.js"):
            p = bridge_dir / fname
            self.assertTrue(p.exists(), f"Missing {p}")
        bridge_js = (bridge_dir / "index.js").read_text(encoding="utf-8")
        for tool_name in (
            "aura_push_card",
            "aura_set_pet_state",
            "aura_inspect_screen_vlm",
            "aura_record_memory",
            "aura_sync_taskboard",
            "aura_request_safe_exec",
        ):
            self.assertIn(tool_name, bridge_js)

    def test_active_watch_policy_multimonitor_and_static_dwell(self):
        from host.pc_live_agent import ActiveWatchPolicy

        policy = ActiveWatchPolicy(dwell_interval_sec=90.0)
        # 1. Immediate initial baseline on connect
        self.assertEqual(
            policy.decide_trigger(has_pixel_diff=False, window_title="Paper.pdf", monitor_rect=(0, 0, 1920, 1080), now_ts=100.0),
            "initial_baseline",
        )
        # 2. Static same window/monitor within 90s -> no spam
        self.assertIsNone(
            policy.decide_trigger(has_pixel_diff=False, window_title="Paper.pdf", monitor_rect=(0, 0, 1920, 1080), now_ts=130.0)
        )
        # 3. Switching to second monitor even with same title -> immediate trigger
        self.assertEqual(
            policy.decide_trigger(has_pixel_diff=False, window_title="Paper.pdf", monitor_rect=(1920, 0, 3840, 1080), now_ts=135.0),
            "window_or_monitor_switch",
        )
        # 4. Remaining completely still for >= 90s -> static_dwell periodic check
        self.assertEqual(
            policy.decide_trigger(has_pixel_diff=False, window_title="Paper.pdf", monitor_rect=(1920, 0, 3840, 1080), now_ts=226.0),
            "static_dwell",
        )

    def test_milestone2_and_4_calendar_input_obsidian_and_aura_v2_assets(self):
        from host.calendar_bridge import CalendarBridge, extract_schedule_from_text
        from host.input_executor import SafeDesktopInputExecutor
        from host.obsidian_bridge import ObsidianBridge

        # 1. Schedule extraction + SQLite calendar store
        cand = extract_schedule_from_text("明天下午3点半开会评审 AURA-X5 架构")
        self.assertIsNotNone(cand)
        self.assertEqual(cand["start_time"], "15:30")
        with tempfile.TemporaryDirectory() as td:
            db_file = Path(td) / "cal.db"
            # Default read-only mode refuses writes to the deprecated store
            ro_missing = CalendarBridge(db_file)
            self.assertEqual(ro_missing.list_upcoming(), [])
            with self.assertRaises(PermissionError):
                ro_missing.add_event(date="2026-12-15", start_time="10:00", title="禁止写入")

            # Explicit legacy fixture construction + read-only candidate deduplication export
            cal = CalendarBridge(db_file, seed_from_desktop_console=False, read_only=False)
            ev = cal.add_event(
                date=cand["date"],
                start_time=cand["start_time"],
                title=cand["title"],
                summary=cand["summary"],
                review_state="pending_review",
            )
            self.assertTrue(cal.set_review_state(ev.id, "confirmed"))
            upcoming = cal.list_upcoming(from_date="2020-01-01")
            self.assertEqual(len(upcoming), 1)
            self.assertEqual(upcoming[0].review_state, "confirmed")
            historical = cal.add_event(date="2019-12-01", start_time="08:30", title="早会", summary="日程归档")
            rejected = cal.add_event(date="2019-12-01", start_time="08:00", title="取消", summary="取消的安排")
            cal.set_review_state(rejected.id, "rejected")
            self.assertEqual([row.id for row in cal.list_month("2019-12")], [historical.id])
            self.assertEqual(cal.list_month("2019-11"), [])
            self.assertEqual(cal.list_month("2019-13"), [])

            ro = CalendarBridge(db_file)
            report = ro.export_import_candidates(
                existing_official_events=[{"date": "2019-12-01", "start_time": "08:30", "title": "早会"}]
            )
            self.assertEqual(report["total"], 2)
            self.assertEqual(len(report["duplicates"]), 1)
            self.assertEqual(len(report["new_candidates"]), 1)
            self.assertEqual(report["new_candidates"][0]["legacy_id"], ev.id)

            # 2. Obsidian vault write & search
            ob = ObsidianBridge(Path(td) / "vault")
            (Path(td) / "vault").mkdir(parents=True, exist_ok=True)
            note = ob.append_daily_note(title="AURA 架构评审", body="完成 1/3+2/3 物理演出重构", project="AURA-X5")
            self.assertTrue(note.exists())
            hits = ob.search_notes("物理演出")
            self.assertEqual(len(hits), 1)

        # 3. Safe input executor approval + bounds + kill-switch enforcement
        exec_ = SafeDesktopInputExecutor(dry_run=True)
        self.assertFalse(exec_.execute_hotkey("ctrl_s", approved=False).ok)
        self.assertTrue(exec_.execute_hotkey("ctrl_s", approved=True).ok)
        self.assertFalse(exec_.click_point(99999, 99999, approved=True).ok)
        self.assertTrue(exec_.click_point(100, 100, approved=True).ok)
        exec_.trigger_kill_switch()
        self.assertFalse(exec_.execute_hotkey("ctrl_s", approved=True).ok)

        # 4. Verify all 6 generated aura_v2 mascot PNG assets exist
        v2_dir = ROOT / "ui_web" / "assets" / "pets" / "aura_v2"
        for fname in ("idle.png", "peeking.png", "privacy.png", "pulling.png", "calendar_run.png", "working_happy.png"):
            p = v2_dir / fname
            self.assertTrue(p.exists() and p.stat().st_size > 10_000, f"Missing or invalid sprite: {p}")

    def test_milestone5_ai_chat_archive_and_local_hub_state(self):
        from host.ai_chat_archive import import_ai_chat_archive
        from host.local_hub import LocalAuraHubState
        from host.memory_store import MemoryStore
        from host.obsidian_bridge import ObsidianBridge

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            # 1. ChatGPT mapping-format export + DeepSeek generic format
            chatgpt_export = td_path / "conversations.json"
            chatgpt_export.write_text(json.dumps([
                {
                    "title": "RDK X5 架构讨论",
                    "create_time": 1765296000,
                    "mapping": {
                        "n1": {"message": {"author": {"role": "user"}, "create_time": 1, "content": {"parts": ["如何设计具身能力插件？"]}}},
                        "n2": {"message": {"author": {"role": "assistant"}, "create_time": 2, "content": {"parts": ["使用 CapabilityRegistry 统一软硬件能力。"]}}},
                    },
                }
            ], ensure_ascii=False), encoding="utf-8")

            vault = td_path / "vault"
            vault.mkdir()
            mem = MemoryStore(td_path / "mem")
            ob = ObsidianBridge(vault)
            res = import_ai_chat_archive(chatgpt_export, memory_store=mem, obsidian_bridge=ob)
            self.assertTrue(res["ok"])
            self.assertEqual(res["imported_count"], 1)
            self.assertEqual(res["obsidian_exported"], 1)
            self.assertTrue(Path(res["obsidian_files"][0]).exists())
            self.assertEqual(len(mem.search(query="RDK X5")), 1)

            # 2. LocalAuraHubState schedule candidate extraction (never writes deprecated SQLite)
            hub = LocalAuraHubState(memory_dir=td_path / "hub_mem", calendar_db=td_path / "hub_cal.db")
            ev = hub.add_calendar_from_text("明天下午4点半跟进 AURA 演示")
            self.assertEqual(ev["start_time"], "16:30")
            self.assertFalse(ev["official_written"])
            self.assertTrue(ev["review_required"])
            self.assertFalse((td_path / "hub_cal.db").exists())
            self.assertEqual(hub.state["active_skit"], "calendar_deliver")
            self.assertGreaterEqual(hub.state["skit_nonce"], 1)

    def test_edge_ocr_reviewer_and_obsidian_locator(self):
        from firmware.edge_ocr_reviewer import EdgeOCRReviewer
        from host.obsidian_bridge import ObsidianBridge

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            rev = EdgeOCRReviewer(log_dir=td_path / "obs", enable_ocr=False)
            rev.record_frame("VSCode - aura_x5", None, fallback_summary="排查 BPU 与 OCR 管线")
            rev.record_frame("Personal Timeline 日历", None, fallback_summary="整理本周截止日程")
            report = rev.build_daily_review()
            self.assertEqual(report["total_observations"], 2)
            self.assertIn("0 云端费用", report["review_text"])
            self.assertEqual(len(report["highlights"]), 2)

            vault = td_path / "vault"
            (vault / "Projects").mkdir(parents=True)
            (vault / "Projects" / "AURA_Plan.md").write_text("# AURA", encoding="utf-8")
            ob = ObsidianBridge(vault)
            locs = ob.locate_files("aura")
            self.assertEqual(len(locs), 1)
            self.assertTrue(locs[0]["rel_path"].endswith("AURA_Plan.md"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

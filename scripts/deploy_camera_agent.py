"""Lossless deployer for Agent-owned CameraController, Discovery Beacon, and Hub upgrades on RDK X5.

Creates a timestamped backup on the board, uploads standalone modules, applies idempotent surgical
hooks to the live `/opt/aura_x5/firmware/hdmi_server.py` (preserving all board-only endpoints),
runs remote `py_compile`, restarts `aura-x5-hdmi`, and verifies live endpoints.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import time
import urllib.request

import paramiko

REPO_ROOT = Path(__file__).resolve().parents[1]
REMOTE_ROOT = "/opt/aura_x5"

FILES_TO_UPLOAD: list[tuple[str, str]] = [
    ("firmware/discovery_beacon.py", "firmware/discovery_beacon.py"),
    ("firmware/agent_telemetry.py", "firmware/agent_telemetry.py"),
    ("firmware/autonomous_orchestrator.py", "firmware/autonomous_orchestrator.py"),
    ("firmware/agent_hub.py", "firmware/agent_hub.py"),
    ("firmware/capability_registry.py", "firmware/capability_registry.py"),
    ("firmware/hub_actions.py", "firmware/hub_actions.py"),
    ("firmware/telemetry_collector.py", "firmware/telemetry_collector.py"),
    ("firmware/face_follow/__init__.py", "firmware/face_follow/__init__.py"),
    ("firmware/face_follow/camera_controller.py", "firmware/face_follow/camera_controller.py"),
    ("firmware/face_follow/camera_manager.py", "firmware/face_follow/camera_manager.py"),
    ("firmware/face_follow/face_follow_service.py", "firmware/face_follow/face_follow_service.py"),
    ("firmware/face_follow/web_dashboard.py", "firmware/face_follow/web_dashboard.py"),
]

REMOTE_HDMI_PATCH = r"""
from pathlib import Path

p = Path('/opt/aura_x5/firmware/hdmi_server.py')
src = p.read_text(encoding='utf-8')
orig = src

# 1. Imports
if 'CameraController' not in src:
    old = 'from face_follow import FaceFollowHTTP, FaceFollowService, ServoController'
    new = 'from face_follow import CameraController, FaceFollowHTTP, FaceFollowService, ServoController'
    if old not in src:
        raise RuntimeError('Missing face_follow import anchor')
    src = src.replace(old, new, 1)

if 'from discovery_beacon import start_discovery_beacon' not in src:
    anchor = 'from agent_hub import AgentHubHTTP, AgentHubService'
    if anchor not in src:
        raise RuntimeError('Missing agent_hub import anchor')
    src = src.replace(anchor, anchor + '\nfrom discovery_beacon import start_discovery_beacon', 1)

# 2. Instantiate camera_owner
if 'camera_owner = CameraController(' not in src:
    old = 'follow_service = FaceFollowService(servo_owner)'
    new = (
        'follow_service = FaceFollowService(servo_owner)\n'
        'camera_owner = CameraController(follow_service, blocked=lambda: core.kill_latched or bool(state_dict.get("privacy_shield")))'
    )
    if old not in src:
        raise RuntimeError('Missing follow_service init anchor')
    src = src.replace(old, new, 1)

# 3. _execute_hub_action: add camera branch & route face_follow through camera_owner
if 'if kind == "camera":' not in src:
    old_ff = '''    if kind == "face_follow":
        global _VOICE_LOOK_TEMP_FOLLOW
        enabled = bool(action.get("enabled", True))
        _VOICE_LOOK_TEMP_FOLLOW = False
        reply = follow_service.set_mode("auto" if enabled else "idle")
        _sync_turntable_state()
        state_dict["face_follow"] = follow_service.status()
        _schedule_coro(broadcast_state())
        return reply'''
    new_ff = '''    if kind == "camera":
        if core.kill_latched or state_dict.get("privacy_shield"):
            return {"ok": False, "blocked": True, "error": "blocked_by_privacy_or_kill"}
        op = str(action.get("op") or action.get("action") or "status").strip().lower()
        actor = str(action.get("actor") or "orchestrator")
        reason = str(action.get("reason") or f"camera_{op}")
        if op in ("open", "wake", "start"):
            res = camera_owner.open(actor=actor, reason=reason, owner=str(action.get("owner") or "agent"), duration_s=action.get("duration_s"), wait_frame_s=float(action.get("wait_frame_s") or 2.5))
        elif op in ("close", "sleep", "stop"):
            res = camera_owner.close(actor=actor, reason=reason)
        elif op == "start_follow":
            res = camera_owner.set_follow(True, actor=actor, reason=reason)
            _sync_turntable_state()
        elif op == "stop_follow":
            res = camera_owner.set_follow(False, actor=actor, reason=reason, close_when_idle=bool(action.get("close_when_idle", False)))
            _sync_turntable_state()
        elif op == "policy":
            res = camera_owner.set_policy(str(action.get("policy") or "agent_only"), actor=actor, reason=reason)
        elif op == "auto_orient":
            if not camera_owner.is_streaming():
                open_res = camera_owner.open(actor=actor, reason=f"自动摆正前唤醒: {reason}", wait_frame_s=3.0)
                if not open_res.get("ok"):
                    return open_res
            res = follow_service.auto_orient(include_tilt=bool(action.get("include_tilt", True)))
        elif op == "set_orientation":
            res = follow_service.set_orientation(rotate=action.get("rotate"), tilt_deg=action.get("tilt_deg"), flip_h=action.get("flip_h"), zoom=action.get("zoom"), expand_tilt=action.get("expand_tilt"))
        elif op == "status":
            res = {"ok": True, "status": camera_owner.status(), "camera": follow_service.camera.status()}
        else:
            return {"ok": False, "error": f"unsupported_camera_op:{op}"}
        state_dict["face_follow"] = follow_service.status()
        state_dict["camera_control"] = camera_owner.status()
        _schedule_coro(broadcast_state())
        return res
    if kind == "face_follow":
        global _VOICE_LOOK_TEMP_FOLLOW
        enabled = bool(action.get("enabled", True))
        _VOICE_LOOK_TEMP_FOLLOW = False
        reply = camera_owner.set_follow(enabled, actor=str(action.get("actor") or "orchestrator"), reason=str(action.get("reason") or ("开启人脸跟随" if enabled else "关闭人脸跟随")), close_when_idle=bool(action.get("close_when_idle", False)))
        _sync_turntable_state()
        state_dict["face_follow"] = follow_service.status()
        state_dict["camera_control"] = camera_owner.status()
        _schedule_coro(broadcast_state())
        return reply'''
    if old_ff not in src:
        raise RuntimeError('Missing face_follow action anchor')
    src = src.replace(old_ff, new_ff, 1)

# 4. Pass camera_owner to AgentHubService
if 'camera_owner=camera_owner,' not in src:
    old = '        servo_owner=servo_owner,\n        execute_action_fn=_execute_hub_action,'
    new = '        servo_owner=servo_owner,\n        camera_owner=camera_owner,\n        execute_action_fn=_execute_hub_action,'
    if old not in src:
        raise RuntimeError('Missing AgentHubService anchor')
    src = src.replace(old, new, 1)

# 5. Remove hardcoded voice temp-follow hijack in /api/event
old_voice_hijack = '''                    if topic in ("voice.speech_start", "voice.transcript", "voice.wake"):
                        if (
                            not state_dict.get("privacy_shield")
                            and not state_dict.get("kill_latched")
                            and follow_service.camera.status().get("streaming")
                        ):
                            if follow_service.mode == "idle":
                                follow_service.set_mode("auto")
                                _VOICE_LOOK_TEMP_FOLLOW = True
                            if _VOICE_LOOK_TEMP_FOLLOW:
                                _VOICE_LOOK_UNTIL = time.monotonic() + 28.0'''
if old_voice_hijack in src:
    src = src.replace(old_voice_hijack, '                    # Camera & face-follow are owned by the Agent (no hardcoded voice hijack)', 1)

# 6. Expose camera_control in /api/status and /api/telemetry/live
old_st = '                state_dict["face_follow"] = follow_service.status()\n                self._send_json({"ok": True, "state": state_dict})'
new_st = '                state_dict["face_follow"] = follow_service.status()\n                state_dict["camera_control"] = camera_owner.status()\n                self._send_json({"ok": True, "state": state_dict})'
if old_st in src:
    src = src.replace(old_st, new_st, 1)

old_tl = '                f_st = follow_service.status()\n                state_dict["face_follow"] = f_st\n                snap = telemetry_collector.snapshot('
new_tl = '                f_st = follow_service.status()\n                state_dict["face_follow"] = f_st\n                state_dict["camera_control"] = camera_owner.status()\n                snap = telemetry_collector.snapshot('
if old_tl in src:
    src = src.replace(old_tl, new_tl, 1)

# 7. Attach AuraHTTPHandler.camera_owner and start_discovery_beacon
if 'AuraHTTPHandler.camera_owner = camera_owner' not in src:
    old = '    AuraHTTPHandler.follow_service = follow_service'
    new = '    AuraHTTPHandler.follow_service = follow_service\n    AuraHTTPHandler.camera_owner = camera_owner'
    if old not in src:
        raise RuntimeError('Missing AuraHTTPHandler.follow_service anchor')
    src = src.replace(old, new, 1)

if 'start_discovery_beacon(' not in src:
    old = '            t.start()\n            return srv, srv.server_port'
    new = '            t.start()\n            start_discovery_beacon(http_port=srv.server_port, state_dict=state_dict, calendar_sync=paired_calendar)\n            return srv, srv.server_port'
    if old not in src:
        raise RuntimeError('Missing start_http_server return anchor')
    src = src.replace(old, new, 1)

# 8. Privacy shield hard shutdown in host_heartbeat
old_priv = '''                if state_dict["privacy_shield"]:
                    state_dict["preview_b64"] = None
                    state_dict["status_banner"] = "PRIVACY SHIELD"
                    state_dict["pet_mood"] = "privacy"
                    if follow_service.mode == "auto":
                        follow_service.set_mode("idle")
                    servo_owner.set_angle(145, source="agent", force=True)'''
new_priv = '''                if state_dict["privacy_shield"]:
                    state_dict["preview_b64"] = None
                    state_dict["status_banner"] = "PRIVACY SHIELD"
                    state_dict["pet_mood"] = "privacy"
                    camera_owner.enforce_safety(reason="隐私护盾开启，强制关闭摄像头")
                    state_dict["camera_control"] = camera_owner.status()
                    servo_owner.set_angle(145, source="agent", force=True)'''
if old_priv in src:
    src = src.replace(old_priv, new_priv, 1)

# 9. telemetry_loop: camera_owner.tick() + user_present reset when standby
old_loop = '''        # Edge YuNet presence observer -> real user_present + proactive greeting & desktop screen wake
        f_status = follow_service.status()
        state_dict["face_follow"] = f_status
        cam_st = f_status.get("camera") or {}
        if cam_st.get("streaming"):
            state_dict["user_present"] = bool((f_status.get("tracker") or {}).get("state") == "locked")'''
new_loop = '''        # Agent-owned camera lease/safety tick & real presence observer
        camera_owner.tick()
        f_status = follow_service.status()
        state_dict["face_follow"] = f_status
        state_dict["camera_control"] = camera_owner.status()
        cam_st = f_status.get("camera") or {}
        if cam_st.get("streaming"):
            state_dict["user_present"] = bool((f_status.get("tracker") or {}).get("state") == "locked")
        else:
            state_dict["user_present"] = None'''
if old_loop in src:
    src = src.replace(old_loop, new_loop, 1)

# 10. main(): respect camera_owner.policy on boot (agent_only stays in standby!)
old_boot = '''    if os.environ.get("AURA_ENABLE_FACE_FOLLOW", "1") == "1":
        follow_service.start()'''
new_boot = '''    if camera_owner.policy == "always_on" and os.environ.get("AURA_ENABLE_FACE_FOLLOW", "1") == "1":
        camera_owner.open(actor="boot", reason="常驻摄像头策略启动")'''
if old_boot in src:
    src = src.replace(old_boot, new_boot, 1)

if src != orig:
    p.write_text(src, encoding='utf-8')
    print('HDMI_SERVER_CAMERA_PATCHED')
else:
    print('HDMI_SERVER_ALREADY_PATCHED')
"""


def _run_ssh(ssh: paramiko.SSHClient, cmd: str, timeout: int = 45) -> tuple[int, str, str]:
    _, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)
    code = stdout.channel.recv_exit_status()
    out = stdout.read().decode("utf-8", errors="replace").strip()
    err = stderr.read().decode("utf-8", errors="replace").strip()
    return code, out, err


def deploy(host: str, user: str = "root", port: int = 22) -> int:
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    print(f"[deploy] Connecting to {user}@{host}:{port} ...")
    ssh.connect(hostname=host, port=port, username=user, timeout=10)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_dir = f"{REMOTE_ROOT}/backup-camera-agent-{stamp}"
    backup_list = [rel for _, rel in FILES_TO_UPLOAD] + ["firmware/hdmi_server.py"]
    code, out, err = _run_ssh(
        ssh,
        f"python3 -c \"import shutil, pathlib; root=pathlib.Path('{REMOTE_ROOT}'); bk=pathlib.Path('{backup_dir}'); "
        f"bk.mkdir(parents=True, exist_ok=True); "
        f"rels={backup_list!r}; n=0\n"
        "for r in rels:\n"
        " p=root/r\n"
        " if p.is_file():\n"
        "  dst=bk/r; dst.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(p, dst); n+=1\n"
        "print(f'BACKUP_OK count={n} dir={bk}')\"",
    )
    if code != 0:
        raise RuntimeError(f"Backup failed: {err or out}")
    print(f"[deploy] {out}")

    sftp = ssh.open_sftp()
    for local_rel, remote_rel in FILES_TO_UPLOAD:
        local_path = REPO_ROOT / local_rel
        if not local_path.is_file():
            raise FileNotFoundError(f"Missing local file: {local_path}")
        remote_path = f"{REMOTE_ROOT}/{remote_rel}"
        remote_parent = str(Path(remote_path).parent).replace("\\", "/")
        _run_ssh(ssh, f"mkdir -p '{remote_parent}'")
        sftp.put(str(local_path), remote_path)
        print(f"  ↑ {local_rel} -> {remote_path}")

    patch_remote = "/tmp/aura_camera_agent_patch.py"
    with sftp.file(patch_remote, "w") as fh:
        fh.write(REMOTE_HDMI_PATCH)
    sftp.close()

    code, out, err = _run_ssh(ssh, f"python3 {patch_remote} && rm -f {patch_remote}")
    if code != 0:
        raise RuntimeError(f"Surgical patch failed:\n{err}\n{out}\nBackup at {backup_dir}")
    print(f"[deploy] Patch: {out}")

    py_files = " ".join(f"'{REMOTE_ROOT}/{r}'" for _, r in FILES_TO_UPLOAD if r.endswith(".py"))
    py_files += f" '{REMOTE_ROOT}/firmware/hdmi_server.py'"
    code, out, err = _run_ssh(ssh, f"python3 -m py_compile {py_files}")
    if code != 0:
        raise RuntimeError(f"Remote py_compile failed:\n{err}\nBackup at {backup_dir}")
    print("[deploy] Remote py_compile OK.")

    print("[deploy] Restarting aura-x5-hdmi.service ...")
    code, out, err = _run_ssh(
        ssh,
        "systemctl restart aura-x5-hdmi && sleep 2 && systemctl is-active aura-x5-hdmi && journalctl -u aura-x5-hdmi -n 12 --no-pager",
        timeout=45,
    )
    print(out)
    if err:
        print("[deploy] stderr:", err)
    ssh.close()
    if code != 0:
        raise RuntimeError(f"Service restart failed (code={code}). Backup at {backup_dir}")

    time.sleep(2.5)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://{host}:18080/api/agent/overview", timeout=8) as resp:
        ov = json.loads(resp.read().decode("utf-8", errors="replace"))
    with opener.open(f"http://{host}:18080/api/telemetry/live", timeout=8) as resp:
        tel = json.loads(resp.read().decode("utf-8", errors="replace"))
    print(
        "[deploy] LIVE VERIFIED OK!",
        f"camera_policy={ov.get('camera', {}).get('policy')},",
        f"power_state={ov.get('camera', {}).get('status', {}).get('power_state')},",
        f"streaming={tel.get('camera', {}).get('camera', {}).get('streaming')},",
        f"cpu={tel.get('compute', {}).get('cpu_total_pct')}%,",
        f"temp={tel.get('compute', {}).get('soc_temp_c')}C,",
        f"dsh_status={tel.get('ai_modules', {}).get('dsh_status')}",
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=os.environ.get("RDK_HOST", "192.168.171.219"))
    parser.add_argument("--user", default=os.environ.get("RDK_USER", "root"))
    args = parser.parse_args()
    return deploy(args.host, args.user)


if __name__ == "__main__":
    raise SystemExit(main())

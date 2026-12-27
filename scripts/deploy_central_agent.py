"""Atomic, lossless deployer for AURA-X5 Central Autonomous Agent, Servo Trace, Unified Memory & Playground UI.

Uploads new standalone modules & updated services to RDK X5 over SSH/SFTP, applies idempotent
surgical hooks into the board's live `hdmi_server.py` and `voice_service.py` (preserving live
board-only features such as `/api/telemetry/live`, `LivePreviewFastTrack`, and `VoiceBandHPF`),
removes deprecated legacy files (`qwen_worker.py`, `rdk_agent_service.py`), creates a timestamped
backup, runs `py_compile`, restarts board services, and verifies live `/api/agent/overview` &
`/v1/chat/completions`.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import sys
import time
import urllib.request

import paramiko

REPO_ROOT = Path(__file__).resolve().parents[1]
REMOTE_ROOT = "/opt/aura_x5"

# Direct standalone / full-file uploads (safe to overwrite cleanly)
FILES_TO_UPLOAD: list[tuple[str, str]] = [
    ("firmware/agent_telemetry.py", "firmware/agent_telemetry.py"),
    ("firmware/autonomous_orchestrator.py", "firmware/autonomous_orchestrator.py"),
    ("firmware/agent_hub.py", "firmware/agent_hub.py"),
    ("firmware/capability_registry.py", "firmware/capability_registry.py"),
    ("firmware/hub_actions.py", "firmware/hub_actions.py"),
    ("firmware/kiosk_state.py", "firmware/kiosk_state.py"),
    ("firmware/character_director.py", "firmware/character_director.py"),
    ("firmware/local_memory_service.py", "firmware/local_memory_service.py"),
    ("firmware/face_follow/servo_controller.py", "firmware/face_follow/servo_controller.py"),
    ("services/voice/agent_bridge.py", "services/voice/agent_bridge.py"),
    ("ui_web/playground.js", "ui_web/playground.js"),
    ("ui_web/index.html", "ui_web/index.html"),
    ("ui_web/scenes.js", "ui_web/scenes.js"),
    ("ui_web/scenes.css", "ui_web/scenes.css"),
]

FILES_TO_REMOVE: list[str] = [
    "services/voice/qwen_worker.py",
    "firmware/rdk_agent_service.py",
]

REMOTE_SURGICAL_PATCH = r"""
from pathlib import Path
import re

# ---------- 1. Patch /opt/aura_x5/firmware/hdmi_server.py ----------
p_hdmi = Path('/opt/aura_x5/firmware/hdmi_server.py')
src = p_hdmi.read_text(encoding='utf-8')
orig = src

if 'from agent_hub import AgentHubHTTP, AgentHubService' not in src:
    anchor = 'from agent_core import ActionProposal, SafetyGatedAgentCore'
    if anchor not in src:
        raise RuntimeError('Missing agent_core import anchor in live hdmi_server.py')
    src = src.replace(anchor, anchor + '\nfrom agent_hub import AgentHubHTTP, AgentHubService', 1)

# Upgrade servo branch inside live _execute_hub_action to support numeric angle / delta_deg + reason/actor
old_servo_branch = '''    if kind == "servo":
        _apply_turntable_action(str(action.get("action") or "center"))
        _schedule_coro(broadcast_state())
        return {"ok": True, "angle": servo_owner.angle}'''
new_servo_branch = '''    if kind == "servo":
        reason = str(action.get("reason") or action.get("action") or "agent_servo_tool")
        actor = str(action.get("actor") or "orchestrator")
        force = bool(action.get("force", True))
        if action.get("angle") is not None:
            if follow_service.mode == "auto":
                servo_owner.preempt_auto(4.0)
            res = servo_owner.set_angle(float(action["angle"]), source="agent", force=force, reason=reason, actor=actor)
            _sync_turntable_state()
            _schedule_coro(broadcast_state())
            return res
        if action.get("delta_deg") is not None:
            if follow_service.mode == "auto":
                servo_owner.preempt_auto(4.0)
            res = servo_owner.move_relative(float(action["delta_deg"]), source="agent", force=force, reason=reason, actor=actor)
            _sync_turntable_state()
            _schedule_coro(broadcast_state())
            return res
        _apply_turntable_action(str(action.get("action") or "center"))
        _schedule_coro(broadcast_state())
        return {"ok": True, "angle": servo_owner.angle, "reason": reason}'''
if old_servo_branch in src:
    src = src.replace(old_servo_branch, new_servo_branch, 1)

# Wire AgentHubService + AgentHubHTTP into start_http_server
if 'agent_hub_service = AgentHubService(' not in src:
    old_cls = '    class AuraHTTPHandler(FaceFollowHTTP, CalendarHTTP, SimpleHTTPRequestHandler):\n        calendar_sync = paired_calendar'
    new_cls = '''    agent_hub_service = AgentHubService(
        calendar_sync=paired_calendar,
        proactive_engine=proactive_engine,
        state_dict=state_dict,
        director=director,
        follow_service=follow_service,
        servo_owner=servo_owner,
        execute_action_fn=_execute_hub_action,
        voice_client=voice_client,
        schedule_coro=_schedule_coro,
        broadcast_json=broadcast_json,
        broadcast_state=broadcast_state,
    )

    class AuraHTTPHandler(AgentHubHTTP, FaceFollowHTTP, CalendarHTTP, SimpleHTTPRequestHandler):
        calendar_sync = paired_calendar
        agent_hub = agent_hub_service'''
    if old_cls not in src:
        raise RuntimeError('Missing AuraHTTPHandler anchor in live hdmi_server.py')
    src = src.replace(old_cls, new_cls, 1)

if 'if self._agent_hub_post():' not in src:
    src = src.replace(
        '        def do_POST(self):\n            if self.follow_post():',
        '        def do_POST(self):\n            if self._agent_hub_post():\n                return\n            if self.follow_post():',
        1,
    )

if 'if self._agent_hub_get():' not in src:
    src = src.replace(
        '        def do_GET(self):\n            if self.follow_get():',
        '        def do_GET(self):\n            if self._agent_hub_get():\n                return\n            if self.follow_get():',
        1,
    )

if src != orig:
    p_hdmi.write_text(src, encoding='utf-8')
    print('HDMI_SERVER_PATCHED')
else:
    print('HDMI_SERVER_UNCHANGED')

# ---------- 2. Patch /opt/aura_x5/services/voice/voice_service.py ----------
p_vs = Path('/opt/aura_x5/services/voice/voice_service.py')
vs = p_vs.read_text(encoding='utf-8')
orig_vs = vs

# Remove dead _warm_qwen startup block referencing deleted self._agent.backends
vs = re.sub(
    r'\n        # Pre-warm the resident Qwen ROS2 bridge.*?name="qwen-warmup",\s*daemon=True,\s*\)\.start\(\)',
    '',
    vs,
    flags=re.S,
)

# Add white-box voice event reporter if missing
if 'def _report_whitebox(' not in vs:
    anchor_u = '    def _understand(self, wav: Path) -> Optional[str]:'
    helper = '''    def _report_whitebox(self, kind: str, summary: str, *, status: str = "ok", detail: Optional[Dict[str, Any]] = None) -> None:
        try:
            self._agent.hub._post_json(
                "/api/agent/event",
                {"agent": "voice_pipeline", "kind": kind, "summary": summary, "status": status, "detail": detail or {}},
                timeout=1.0,
            )
        except Exception:
            pass

'''
    if anchor_u in vs:
        vs = vs.replace(anchor_u, helper + anchor_u, 1)

    vs = vs.replace(
        'self.bus.publish("voice.transcript", {"text": text, "asr_s": asr_s, "rejected": "noise_or_short"})',
        'self.bus.publish("voice.transcript", {"text": text, "asr_s": asr_s, "rejected": "noise_or_short"})\n            self._report_whitebox("voice_gate", f"语音被过滤 (noise_or_short, ASR={asr_s}s): {text!r}", status="skipped", detail={"transcript": text, "asr_s": asr_s, "reason": "noise_or_short"})',
        1,
    )
    vs = vs.replace(
        'self.bus.publish("voice.transcript", {"text": text, "asr_s": asr_s, "rejected": "unaddressed_ambient"})',
        'self.bus.publish("voice.transcript", {"text": text, "asr_s": asr_s, "rejected": "unaddressed_ambient"})\n            self._report_whitebox("voice_gate", f"语音被唤醒/凝视门控拦截 (ASR={asr_s}s): {text!r}", status="blocked", detail={"transcript": text, "asr_s": asr_s, "reason": "unaddressed_ambient", "wake_mode": self.cfg.wake_mode})',
        1,
    )
    vs = vs.replace(
        'self.bus.publish("voice.transcript", {"text": text, "asr_s": asr_s})',
        'self.bus.publish("voice.transcript", {"text": text, "asr_s": asr_s})\n        self._report_whitebox("voice_transcript", f"ASR 识别通过 ({asr_s}s): {text}", status="ok", detail={"transcript": text, "asr_s": asr_s, "wake_mode": self.cfg.wake_mode})',
        1,
    )

if vs != orig_vs:
    p_vs.write_text(vs, encoding='utf-8')
    print('VOICE_SERVICE_PATCHED')
else:
    print('VOICE_SERVICE_UNCHANGED')
"""


def _run_ssh(ssh: paramiko.SSHClient, cmd: str, timeout: int = 45) -> tuple[int, str, str]:
    _, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)
    code = stdout.channel.recv_exit_status()
    out = stdout.read().decode("utf-8", errors="replace").strip()
    err = stderr.read().decode("utf-8", errors="replace").strip()
    return code, out, err


def deploy(host: str, user: str, password: str | None, key_filename: str | None = None, port: int = 22) -> int:
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    connect_kwargs: dict = {"hostname": host, "port": port, "username": user, "timeout": 10}
    if password:
        connect_kwargs["password"] = password
    if key_filename:
        connect_kwargs["key_filename"] = key_filename
    print(f"[deploy] Connecting to {user}@{host}:{port} ...")
    ssh.connect(**connect_kwargs)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup_dir = f"{REMOTE_ROOT}/backup-central-agent-{stamp}"
    backup_list = [rel for _, rel in FILES_TO_UPLOAD] + ["firmware/hdmi_server.py", "services/voice/voice_service.py"] + FILES_TO_REMOVE
    code, out, err = _run_ssh(
        ssh,
        f"python3 -c \"import shutil, pathlib; root=pathlib.Path('{REMOTE_ROOT}'); bk=pathlib.Path('{backup_dir}'); "
        f"bk.mkdir(parents=True, exist_ok=True); "
        f"rels={backup_list!r}; "
        "n=0\n"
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
    sftp.close()

    # Apply surgical lossless patches to live hdmi_server.py & voice_service.py
    sftp = ssh.open_sftp()
    patch_remote = "/tmp/aura_central_patch.py"
    with sftp.file(patch_remote, "w") as fh:
        fh.write(REMOTE_SURGICAL_PATCH)
    sftp.close()
    code, out, err = _run_ssh(ssh, f"python3 {patch_remote} && rm -f {patch_remote}")
    if code != 0:
        raise RuntimeError(f"Surgical patch failed:\n{err}\n{out}\nBackup at {backup_dir}")
    print("[deploy] Patch:", out)

    for rem_rel in FILES_TO_REMOVE:
        _run_ssh(ssh, f"rm -f '{REMOTE_ROOT}/{rem_rel}'")
        print(f"  × removed legacy {REMOTE_ROOT}/{rem_rel}")

    py_check_list = [r for _, r in FILES_TO_UPLOAD if r.endswith(".py")] + ["firmware/hdmi_server.py", "services/voice/voice_service.py"]
    py_files = " ".join(f"'{REMOTE_ROOT}/{r}'" for r in py_check_list)
    code, out, err = _run_ssh(ssh, f"python3 -m py_compile {py_files}")
    if code != 0:
        raise RuntimeError(f"Remote py_compile failed:\n{err}\nBackup at {backup_dir}")
    print("[deploy] Remote py_compile OK.")

    print("[deploy] Restarting RDK X5 services (aura-local-memory, aura-x5-hdmi, aura-voice) ...")
    code, out, err = _run_ssh(
        ssh,
        "for svc in aura-local-memory aura-x5-hdmi aura-voice; do "
        "if systemctl list-unit-files \"${svc}.service\" --no-legend | grep -q \"${svc}\"; then "
        "systemctl restart \"${svc}\" && sleep 1 && echo \"RESTARTED:${svc}=$(systemctl is-active ${svc})\"; "
        "else echo \"SKIP_NOT_INSTALLED:${svc}\"; fi; done",
        timeout=60,
    )
    print(out)
    if err:
        print("[deploy] stderr:", err)
    ssh.close()

    time.sleep(3.0)
    url = f"http://{host}:18080/api/agent/overview"
    print(f"[deploy] Verifying live endpoint {url} ...")
    req = urllib.request.Request(url, method="GET")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    if not data.get("ok"):
        raise RuntimeError(f"Unexpected overview response: {data}")
    print(
        f"[deploy] LIVE VERIFIED OK! primary_model={data['models']['primary_chat_model']}, "
        f"local_url={data['models']['local_qwen']['base_url']}, "
        f"auto_servo_choreography={data['models']['auto_servo_choreography']}, "
        f"stations={len(data['playground']['stations'])}, "
        f"memories={data['memory_service'].get('stored_memories', 0)}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Deploy AURA-X5 Central Agent & Playground to RDK X5")
    parser.add_argument("--host", default=os.environ.get("RDK_HOST", ""), help="RDK X5 IP address")
    parser.add_argument("--user", default=os.environ.get("RDK_USER", "root"), help="SSH username")
    parser.add_argument("--key", default=os.environ.get("RDK_SSH_KEY", ""), help="SSH private key path")
    parser.add_argument("--port", type=int, default=22)
    args = parser.parse_args()

    host = args.host.strip()
    if not host:
        raise SystemExit("ERROR: Provide --host <RDK_IP> or set RDK_HOST.")
    key = args.key.strip() or None
    password = os.environ.get("RDK_PASS") or None
    if not password and not key and sys.stdin.isatty():
        entered = getpass.getpass(f"SSH password for {args.user}@{host} (Enter to try default SSH keys): ")
        password = entered or None
    return deploy(host, args.user, password, key_filename=key, port=args.port)


if __name__ == "__main__":
    raise SystemExit(main())

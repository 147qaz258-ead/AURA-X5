"""Atomic idempotent deployer for RDK X5 8-second live OCR -> Jev fast-track.

Uploads `aura_x5/firmware/host_preview.py` and surgically patches `/opt/aura_x5/firmware/hdmi_server.py`
with automatic backup, `py_compile` verification, service restart, and live `/api/tasks/sessions` check.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import paramiko

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCAL_HOST_PREVIEW = REPO_ROOT / "firmware" / "host_preview.py"

REMOTE_PATCH_SCRIPT = r"""
from pathlib import Path

p = Path('/opt/aura_x5/firmware/hdmi_server.py')
src = p.read_text(encoding='utf-8')
orig = src

# 1. Import LivePreviewFastTrack alongside apply_host_preview
if 'LivePreviewFastTrack' not in src:
    old_imp = 'from host_preview import apply_host_preview'
    if old_imp not in src:
        raise RuntimeError(f'Missing anchor: {old_imp}')
    src = src.replace(
        old_imp,
        'from host_preview import LivePreviewFastTrack, apply_host_preview',
        1,
    )

# 2. Define shared _run_proactive_ingest + live_fast_track right after task_tracker init
if 'def _run_proactive_ingest(' not in src:
    anchor_tt = 'task_tracker = TaskSessionTracker(on_rollup=_rollup_session_to_local_memory)'
    if anchor_tt not in src:
        raise RuntimeError(f'Missing anchor: {anchor_tt}')
    helper_block = '''task_tracker = TaskSessionTracker(on_rollup=_rollup_session_to_local_memory)


def _run_proactive_ingest(
    w_title: str,
    p_name: str,
    ocr_text: str,
    *,
    source: str = "auto_daemon",
    force: bool = False,
) -> dict:
    # Unified board-side Jev -> TaskTracker -> ProactiveEngine ingest pipeline.
    dec = jev_router.evaluate(
        window_title=w_title,
        process_name=p_name,
        ocr_text=ocr_text,
        force=force,
    )
    out = {"ok": True, "decision": dec.to_dict(), "proposal": None, "task_session": None}

    if dec.route in ("MEMORY_SILENT", "PROACTIVE_NOW"):
        tr = task_tracker.record(
            window_title=w_title,
            process_name=p_name,
            ocr_text=ocr_text,
            choice=dec.choice,
        )
        out["task_session"] = tr.get("session")
        esc = tr.get("stuck_escalation")
        if esc and dec.route != "PROACTIVE_NOW":
            _set_analyzing(True, stage="proactive", label="检测到连续报错 · 准备协助…", snippet=esc["title"])
            prop_res = proactive_engine.observe(
                window_title=w_title,
                process_name=p_name,
                text_excerpt=esc["prompt"],
                source="stuck_error_tracker",
                force=True,
                preferred_action="dispatch_dsh",
            )
            out["proposal"] = prop_res.get("proposal")
            out["stuck_escalation"] = True
            _set_analyzing(False, stage="proactive", snippet=esc["title"], hold_s=4.0)
        elif dec.route == "PROACTIVE_NOW":
            _set_analyzing(True, stage="proactive", label="发现高价值日程/事项…", snippet=w_title or dec.reason)
            enriched = ocr_text
            if dec.preferred_action == "dispatch_dsh":
                dsh_ctx = task_tracker.build_dsh_context()
                if dsh_ctx:
                    enriched = f"{ocr_text}\\n\\n[近期关联任务上下文]\\n{dsh_ctx}"
            prop_res = proactive_engine.observe(
                window_title=w_title,
                process_name=p_name,
                text_excerpt=enriched,
                source=source,
                force=force,
                preferred_action=dec.preferred_action,
            )
            out["proposal"] = prop_res.get("proposal")
            _set_analyzing(False, stage="proactive", snippet=str((out["proposal"] or {}).get("title") or dec.reason), hold_s=4.5)
        else:
            def _bg_distill(t=w_title, c=ocr_text, s=source):
                try:
                    _local_mem_request(
                        "/distill",
                        {"title": t, "content": c, "source_type": s, "mode": "fast_rule", "persist": True},
                        timeout=12.0,
                    )
                except Exception:
                    pass
            threading.Thread(target=_bg_distill, daemon=True).start()
    return out


live_fast_track = LivePreviewFastTrack(
    ocr_reviewer=ocr_reviewer,
    on_ingest=lambda wt, pn, txt: _run_proactive_ingest(
        wt, pn, txt, source="live_preview_ocr", force=False
    ),
    set_analyzing=_set_analyzing,
    min_interval_s=8.0,
)'''
    src = src.replace(anchor_tt, helper_block, 1)

# 3. Update /api/host/preview to unpack (res, rgb_img) and trigger live_fast_track
if 'live_fast_track.maybe_schedule(' not in src:
    old_preview = '''            if self.path == "/api/host/preview":
                try:
                    payload = self._read_json_body(max_bytes=2 * 1024 * 1024)
                    res = apply_host_preview(state_dict, payload, kill_latched=bool(core.kill_latched))
                    _schedule_coro(broadcast_state())
                    self._send_json(res, 200)
                except Exception as exc:
                    self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 400)
                return'''
    new_preview = '''            if self.path == "/api/host/preview":
                try:
                    payload = self._read_json_body(max_bytes=3 * 1024 * 1024)
                    res, rgb_img = apply_host_preview(state_dict, payload, kill_latched=bool(core.kill_latched))
                    _schedule_coro(broadcast_state())
                    if res.get("streaming") and rgb_img is not None:
                        live_fast_track.maybe_schedule(
                            window_title=str(payload.get("window_title") or ""),
                            process_name=str(payload.get("process_name") or ""),
                            rgb_img=rgb_img,
                            jpeg_b64=str(state_dict.get("preview_b64") or ""),
                        )
                    self._send_json(res, 200)
                except Exception as exc:
                    self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 400)
                return'''
    if old_preview not in src:
        raise RuntimeError('Missing exact /api/host/preview block')
    src = src.replace(old_preview, new_preview, 1)

# 4. Delegate /api/proactive/ingest to _run_proactive_ingest
start_ing = '            if self.path == "/api/proactive/ingest":'
end_ing = '            if self.path == "/api/proactive/observe":'
if '_run_proactive_ingest(' not in src[src.index(start_ing):src.index(end_ing)]:
    i0 = src.index(start_ing)
    i1 = src.index(end_ing)
    new_ingest = '''            if self.path == "/api/proactive/ingest":
                try:
                    payload = self._read_json_body(max_bytes=65536)
                    w_title = str(payload.get("window_title") or "")
                    p_name = str(payload.get("process_name") or "")
                    ocr_text = str(payload.get("ocr_text") or payload.get("text_excerpt") or "")
                    source = str(payload.get("source") or "auto_daemon")
                    force = bool(payload.get("force", False))
                    out = _run_proactive_ingest(w_title, p_name, ocr_text, source=source, force=force)
                    self._send_json(out, 200)
                    return
                except Exception as exc:
                    _set_analyzing(False, stage="proactive", hold_s=1.0)
                    self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 400)
                    return
'''
    src = src[:i0] + new_ingest + src[i1:]

# 5. Expose fast_track stats in /api/tasks/sessions
if '"fast_track": dict(live_fast_track.stats)' not in src:
    old_sess = '''            if self.path.startswith("/api/tasks/sessions"):
                self._send_json({
                    "ok": True,
                    "jev": jev_router.status(),
                    "sessions": task_tracker.list_sessions(12),
                })'''
    new_sess = '''            if self.path.startswith("/api/tasks/sessions"):
                self._send_json({
                    "ok": True,
                    "jev": jev_router.status(),
                    "fast_track": dict(live_fast_track.stats),
                    "sessions": task_tracker.list_sessions(12),
                })'''
    if old_sess not in src:
        raise RuntimeError('Missing exact /api/tasks/sessions block')
    src = src.replace(old_sess, new_sess, 1)

if src == orig:
    print('NO_CHANGES_NEEDED')
else:
    p.write_text(src, encoding='utf-8')
    print('PATCHED_OK')
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="192.168.18.219")
    parser.add_argument("--user", default="root")
    parser.add_argument("--password", default="root")
    args = parser.parse_args()

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(args.host, username=args.user, password=args.password, timeout=10, banner_timeout=15)

    def run(cmd: str) -> str:
        _, out, err = ssh.exec_command(cmd)
        rc = out.channel.recv_exit_status()
        stdout = out.read().decode("utf-8", errors="replace").strip()
        stderr = err.read().decode("utf-8", errors="replace").strip()
        if rc != 0:
            raise RuntimeError(f"Command failed ({rc}): {cmd}\nSTDOUT:\n{stdout}\nSTDERR:\n{stderr}")
        return stdout

    print(f"[1/5] Backing up existing files on {args.host}...")
    run("mkdir -p /opt/aura_x5/backups/pre-fasttrack && cp -n /opt/aura_x5/firmware/hdmi_server.py /opt/aura_x5/backups/pre-fasttrack/ && cp -n /opt/aura_x5/firmware/host_preview.py /opt/aura_x5/backups/pre-fasttrack/ || true")

    print("[2/5] Uploading host_preview.py...")
    sftp = ssh.open_sftp()
    sftp.put(str(LOCAL_HOST_PREVIEW), "/opt/aura_x5/firmware/host_preview.py")
    with sftp.open("/tmp/patch_hdmi_fasttrack.py", "w") as f:
        f.write(REMOTE_PATCH_SCRIPT)
    sftp.close()

    print("[3/5] Surgically patching /opt/aura_x5/firmware/hdmi_server.py...")
    print("   ", run("python3 /tmp/patch_hdmi_fasttrack.py && rm -f /tmp/patch_hdmi_fasttrack.py"))

    print("[4/5] Compiling and restarting aura-x5-hdmi.service...")
    run("python3 -m py_compile /opt/aura_x5/firmware/host_preview.py /opt/aura_x5/firmware/hdmi_server.py")
    run("systemctl restart aura-x5-hdmi.service")
    time.sleep(3.0)

    print("[5/5] Verifying live /api/tasks/sessions and services...")
    services = run("systemctl is-active aura-x5-hdmi aura-dsh aura-local-memory aura-x5-llm aura-voice aura-gesture")
    rw_line = run("mount | grep ' / '")
    sessions_raw = run("curl -fsS http://127.0.0.1:18080/api/tasks/sessions")
    sessions = json.loads(sessions_raw)
    print("Services:", services.replace("\n", ", "))
    print("Root mount:", rw_line)
    print("fast_track:", sessions.get("fast_track"))
    print("jev:", sessions.get("jev"))
    ssh.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

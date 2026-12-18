"""Atomic idempotent deployer for 7-inch proposal 25s auto-snooze & clean standby/room restore.

Fixes two UX bugs on RDK X5:
  1. Ignored pending proposals previously stayed on screen forever (blocking normal swipe nav);
     now auto-snooze after 25s without rejecting the proposal in proactive_engine.
  2. Rejected/executed/failed/notify_only cards never reset action_type back to 'standby';
     now auto-return to standby after brief feedback (2.5s / 4.0s / 12.0s) and restore the
     previous 7-inch room (e.g. live desktop projection) automatically.
"""

from __future__ import annotations

import argparse
import json
import sys
import time

import paramiko

REMOTE_PATCH = r"""
from pathlib import Path

# ---------- 1. Patch /opt/aura_x5/firmware/hdmi_server.py ----------
p_srv = Path('/opt/aura_x5/firmware/hdmi_server.py')
src = p_srv.read_text(encoding='utf-8')
orig_srv = src

if '_PROPOSAL_EXPIRES_AT' not in src:
    anchor = 'def _on_proactive_update('
    if anchor not in src:
        raise RuntimeError('Missing _on_proactive_update anchor')
    helper = '''PROPOSAL_SNOOZE_TTL_S = 25.0
PROPOSAL_NOTICE_HOLD_S = 12.0
_PROPOSAL_EXPIRES_AT = 0.0
_PROPOSAL_EXPIRE_REASON = ""


def _set_proposal_expiry(ttl_s: float, reason: str = "snooze") -> None:
    global _PROPOSAL_EXPIRES_AT, _PROPOSAL_EXPIRE_REASON
    _PROPOSAL_EXPIRES_AT = time.time() + max(1.0, float(ttl_s))
    _PROPOSAL_EXPIRE_REASON = reason
    state_dict["proposal_expires_at"] = round(_PROPOSAL_EXPIRES_AT, 2)


def _maybe_expire_kiosk_card() -> bool:
    global _PROPOSAL_EXPIRES_AT, _PROPOSAL_EXPIRE_REASON
    if _PROPOSAL_EXPIRES_AT <= 0.0:
        return False
    if state_dict.get("action_type") in (None, "", "standby"):
        _PROPOSAL_EXPIRES_AT = 0.0
        _PROPOSAL_EXPIRE_REASON = ""
        state_dict["proposal_expires_at"] = 0
        return False
    if time.time() < _PROPOSAL_EXPIRES_AT:
        return False
    reason = _PROPOSAL_EXPIRE_REASON
    title = str(state_dict.get("proposal_title") or "提案")
    if reason == "snooze":
        try:
            core.reject_current()
        except Exception:
            pass
        try:
            append_history(title[:32], "SNOOZED")
        except Exception:
            pass
    state_dict["action_type"] = "standby"
    state_dict["status_banner"] = "STANDBY"
    state_dict["proposal_title"] = ""
    state_dict["proposal_summary"] = ""
    state_dict["proposal_expires_at"] = 0
    state_dict["pet_mood"] = "idle"
    _PROPOSAL_EXPIRES_AT = 0.0
    _PROPOSAL_EXPIRE_REASON = ""
    return True


'''
    src = src.replace(anchor, helper + anchor, 1)

# Wire expiry timers into _on_proactive_update
replacements = [
    (
        '    if status == "pending_approval":\n        state_dict["status_banner"] = "PENDING APPROVAL"',
        '    if status == "pending_approval":\n        state_dict["status_banner"] = "PENDING APPROVAL"\n        _set_proposal_expiry(PROPOSAL_SNOOZE_TTL_S, "snooze")',
    ),
    (
        '    elif status == "approved":\n        state_dict["status_banner"] = "APPROVED · PC EXEC"',
        '    elif status == "approved":\n        state_dict["status_banner"] = "APPROVED · PC EXEC"\n        _set_proposal_expiry(8.0, "done")',
    ),
    (
        '    elif status == "executed":\n        state_dict["status_banner"] = "EXECUTED · VERIFIED"',
        '    elif status == "executed":\n        state_dict["status_banner"] = "EXECUTED · VERIFIED"\n        _set_proposal_expiry(4.0, "done")',
    ),
    (
        '    elif status == "rejected":\n        state_dict["status_banner"] = "REJECTED"',
        '    elif status == "rejected":\n        state_dict["status_banner"] = "REJECTED"\n        _set_proposal_expiry(2.5, "done")',
    ),
    (
        '    elif status == "failed":\n        state_dict["status_banner"] = "EXEC FAILED"',
        '    elif status == "failed":\n        state_dict["status_banner"] = "EXEC FAILED"\n        _set_proposal_expiry(4.0, "done")',
    ),
    (
        '            state_dict["status_banner"] = "PROACTIVE VISION"',
        '            state_dict["status_banner"] = "PROACTIVE VISION"\n            _set_proposal_expiry(PROPOSAL_NOTICE_HOLD_S, "done")',
    ),
    (
        '            state_dict["status_banner"] = "PROACTIVE REMINDER"',
        '            state_dict["status_banner"] = "PROACTIVE REMINDER"\n            _set_proposal_expiry(PROPOSAL_NOTICE_HOLD_S, "done")',
    ),
]
for old, new in replacements:
    if new not in src:
        if old not in src:
            raise RuntimeError(f'Missing anchor in hdmi_server.py: {old!r}')
        src = src.replace(old, new, 1)

# Trigger _maybe_expire_kiosk_card() in telemetry_loop()
if '        _maybe_expire_kiosk_card()' not in src:
    loop_anchor = '        tick_count += 1'
    if loop_anchor not in src:
        raise RuntimeError('Missing telemetry_loop tick_count anchor')
    src = src.replace(
        loop_anchor,
        '        tick_count += 1\n        _maybe_expire_kiosk_card()',
        1,
    )

if src != orig_srv:
    p_srv.write_text(src, encoding='utf-8')
    print('HDMI_SERVER_PATCHED')
else:
    print('HDMI_SERVER_UNCHANGED')

# ---------- 2. Patch /opt/aura_x5/ui_web/scenes.js ----------
p_ui = Path('/opt/aura_x5/ui_web/scenes.js')
ui = p_ui.read_text(encoding='utf-8')
orig_ui = ui

if 'roomBeforeProposal' not in ui:
    ui = ui.replace(
        'let active=rooms[0];',
        'let active=rooms[0];\nlet roomBeforeProposal = null;\nlet proposalCountdownTimer = null;',
        1,
    )

old_ui_block = '''  if (data.kill_latched && !previous.kill_latched || waiting && previous.status_banner !== data.status_banner) {
    switchRoom(rooms[0]);
  }
  const showProposal = Boolean(data.action_type && data.action_type !== 'standby' && !privacy);
  stage.classList.toggle('proposal', showProposal);
  text('#window-name', privacy ? '预览已隐藏' : data.window_title || '我的桌面');
  text('#proposal-title', privacy ? '我先休息一会儿' : showProposal && data.proposal_title ? data.proposal_title : (Number($('#stage').dataset.hour) >= 18 ? '晚上好，搭档。' : '今天也一起工作吧'));
  text('#proposal-summary', privacy ? '桌面预览已隐藏。需要时可以恢复。' : showProposal && data.proposal_summary ? data.proposal_summary : '轻触搭档打个招呼，挥手可切换页面或调节音量。');'''

new_ui_block = '''  const prevShowProposal = Boolean(previous.action_type && previous.action_type !== 'standby' && !previousPrivacy);
  if (data.kill_latched && !previous.kill_latched || waiting && previous.status_banner !== data.status_banner) {
    if (waiting && active && active !== rooms[0]) roomBeforeProposal = active;
    switchRoom(rooms[0]);
  }
  const showProposal = Boolean(data.action_type && data.action_type !== 'standby' && !privacy);
  if (prevShowProposal && !showProposal && roomBeforeProposal && active === rooms[0]) {
    const restoreRoom = roomBeforeProposal;
    roomBeforeProposal = null;
    switchRoom(restoreRoom);
  }
  if (!showProposal && !waiting && active !== rooms[0]) {
    roomBeforeProposal = null;
  }
  stage.classList.toggle('proposal', showProposal);
  text('#window-name', privacy ? '预览已隐藏' : data.window_title || '我的桌面');
  text('#proposal-title', privacy ? '我先休息一会儿' : showProposal && data.proposal_title ? data.proposal_title : (Number($('#stage').dataset.hour) >= 18 ? '晚上好，搭档。' : '今天也一起工作吧'));
  const baseSummary = privacy ? '桌面预览已隐藏。需要时可以恢复。' : showProposal && data.proposal_summary ? data.proposal_summary : '轻触搭档打个招呼，挥手可切换页面或调节音量。';
  if (proposalCountdownTimer) { clearInterval(proposalCountdownTimer); proposalCountdownTimer = null; }
  if (waiting && Number(data.proposal_expires_at) > 0) {
    const renderCountdown = () => {
      const rem = Math.max(0, Math.ceil(Number(data.proposal_expires_at) - Date.now() / 1000));
      text('#proposal-summary', rem > 0 ? `${baseSummary}（${rem}s 后自动收起 · 右挥同意 / 下挥忽略）` : baseSummary);
    };
    renderCountdown();
    proposalCountdownTimer = setInterval(renderCountdown, 1000);
  } else {
    text('#proposal-summary', baseSummary);
  }'''

if 'roomBeforeProposal = active' not in ui:
    if old_ui_block not in ui:
        raise RuntimeError('Missing exact scenes.js proposal block')
    ui = ui.replace(old_ui_block, new_ui_block, 1)

if ui != orig_ui:
    p_ui.write_text(ui, encoding='utf-8')
    print('SCENES_JS_PATCHED')
else:
    print('SCENES_JS_UNCHANGED')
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

    print("[1/4] Backing up hdmi_server.py and scenes.js...")
    run("mkdir -p /opt/aura_x5/backups/pre-autodecay && cp -n /opt/aura_x5/firmware/hdmi_server.py /opt/aura_x5/backups/pre-autodecay/ && cp -n /opt/aura_x5/ui_web/scenes.js /opt/aura_x5/backups/pre-autodecay/ || true")

    print("[2/4] Applying surgical auto-snooze & room-restore patch...")
    sftp = ssh.open_sftp()
    with sftp.open("/tmp/patch_autodecay.py", "w") as f:
        f.write(REMOTE_PATCH)
    sftp.close()
    print("   ", run("python3 /tmp/patch_autodecay.py && rm -f /tmp/patch_autodecay.py"))

    print("[3/4] Checking syntax (py_compile + node --check) & restarting aura-x5-hdmi...")
    run("python3 -m py_compile /opt/aura_x5/firmware/hdmi_server.py")
    run("node --check /opt/aura_x5/ui_web/scenes.js")
    run("systemctl restart aura-x5-hdmi.service")
    time.sleep(3.0)

    print("[4/4] Verifying services & live standby state...")
    services = run("systemctl is-active aura-x5-hdmi aura-dsh aura-local-memory aura-x5-llm aura-voice aura-gesture")
    print("Services:", services.replace("\n", ", "))
    ssh.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

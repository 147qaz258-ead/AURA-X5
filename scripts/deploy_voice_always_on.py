"""Atomic idempotent deployer for always-on conversational voice on RDK X5.

Fixes three verified voice bottlenecks:
  1. 80-245Hz low-frequency hum inflated broadband VAD floor to 0.010-0.024 (onset up to 0.063),
     drowning normal conversational speech. Adds a 2nd-order Butterworth 260Hz HPF (`VoiceBandHPF`)
     inside `StreamingVAD` so VAD triggers cleanly on 300-3400Hz human speech formants.
  2. Default `wake_mode="smart"` silently dropped speech whenever the user was looking at PC
     monitors instead of the robot camera. Switches default to `wake_mode="always"` (still
     switchable via POST /mode).
  3. 12s `idle_timeout_s` restarted `arecord` + 0.5s recalibration every 12s (creating blind
     spots and BrokenPipeError log spam). Extends `idle_timeout_s` to 45s and silences
     harmless BrokenPipeError in ControlHandler._send().
"""

from __future__ import annotations

import argparse
import json
import sys
import time

import paramiko

REMOTE_PATCH = r"""
from pathlib import Path

# ---------- 1. Patch /opt/aura_x5/services/voice/capture.py ----------
p_cap = Path('/opt/aura_x5/services/voice/capture.py')
cap = p_cap.read_text(encoding='utf-8')
orig_cap = cap

if 'class VoiceBandHPF:' not in cap:
    anchor_dc = 'def decode_left_channel_16k('
    if anchor_dc not in cap:
        raise RuntimeError('Missing decode_left_channel_16k anchor in capture.py')
    hpf_cls = '''class VoiceBandHPF:
    # 2nd-order Butterworth high-pass filter (260Hz @ 16kHz) rejecting 50-240Hz hum for VAD.

    def __init__(self, cutoff_hz: float = 260.0, sample_rate: int = TARGET_RATE):
        w0 = 2.0 * math.pi * cutoff_hz / float(sample_rate)
        cos_w0 = math.cos(w0)
        sin_w0 = math.sin(w0)
        alpha = sin_w0 / math.sqrt(2.0)  # Q = 0.7071 (Butterworth)
        a0 = 1.0 + alpha
        self.b0 = ((1.0 + cos_w0) * 0.5) / a0
        self.b1 = (-(1.0 + cos_w0)) / a0
        self.b2 = ((1.0 + cos_w0) * 0.5) / a0
        self.a1 = (-2.0 * cos_w0) / a0
        self.a2 = (1.0 - alpha) / a0
        self.x1 = 0.0
        self.x2 = 0.0
        self.y1 = 0.0
        self.y2 = 0.0

    def rms(self, samples: List[float]) -> float:
        b0, b1, b2, a1, a2 = self.b0, self.b1, self.b2, self.a1, self.a2
        x1, x2, y1, y2 = self.x1, self.x2, self.y1, self.y2
        sq_sum = 0.0
        for x in samples:
            y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
            x2, x1 = x1, x
            y2, y1 = y1, y
            sq_sum += y * y
        self.x1, self.x2, self.y1, self.y2 = x1, x2, y1, y2
        return math.sqrt(sq_sum / max(1, len(samples)))


'''
    cap = cap.replace(anchor_dc, hpf_cls + anchor_dc, 1)

# Tune VadConfig defaults for 260Hz-filtered human speech pickup
vad_replacements = [
    ('    onset_ratio: float = 2.6', '    onset_ratio: float = 2.05'),
    ('    sustain_ratio: float = 1.55', '    sustain_ratio: float = 1.38'),
    ('    onset_chunks: int = 3', '    onset_chunks: int = 2'),
    ('    idle_timeout_s: float = 15.0', '    idle_timeout_s: float = 45.0'),
    ('    abs_min_raw: float = 0.0045', '    abs_min_raw: float = 0.0018'),
]
for old, new in vad_replacements:
    if old in cap:
        cap = cap.replace(old, new, 1)

# Wire VoiceBandHPF into StreamingVAD.record()
if 'voice_hpf = VoiceBandHPF(' not in cap:
    old_dc_init = '        dc = DCBlocker()'
    if old_dc_init not in cap:
        raise RuntimeError('Missing dc = DCBlocker() anchor in capture.py')
    cap = cap.replace(
        old_dc_init,
        '        dc = DCBlocker()\n        voice_hpf = VoiceBandHPF(cutoff_hz=260.0, sample_rate=TARGET_RATE)',
        1,
    )
    old_cal = '                floats, raw_lvl = dc.process(decode_left_channel_16k(raw))\n                calib_levels.append(raw_lvl)'
    new_cal = '                floats, _ = dc.process(decode_left_channel_16k(raw))\n                raw_lvl = voice_hpf.rms(floats)\n                calib_levels.append(raw_lvl)'
    if old_cal not in cap:
        raise RuntimeError('Missing calibration dc.process anchor in capture.py')
    cap = cap.replace(old_cal, new_cal, 1)

    old_loop = '                floats, raw_lvl = dc.process(decode_left_channel_16k(raw))\n                now = time.monotonic()'
    new_loop = '                floats, _ = dc.process(decode_left_channel_16k(raw))\n                raw_lvl = voice_hpf.rms(floats)\n                now = time.monotonic()'
    if old_loop not in cap:
        raise RuntimeError('Missing loop dc.process anchor in capture.py')
    cap = cap.replace(old_loop, new_loop, 1)

if cap != orig_cap:
    p_cap.write_text(cap, encoding='utf-8')
    print('CAPTURE_PY_PATCHED')
else:
    print('CAPTURE_PY_UNCHANGED')

# ---------- 2. Patch /opt/aura_x5/services/voice/voice_service.py ----------
p_vs = Path('/opt/aura_x5/services/voice/voice_service.py')
vs = p_vs.read_text(encoding='utf-8')
orig_vs = vs

vs_replacements = [
    ('    idle_timeout_s: float = 12.0', '    idle_timeout_s: float = 45.0'),
    (
        '    wake_mode: str = os.environ.get("AURA_VOICE_WAKE_MODE", "smart")  # smart (visual-gaze+wakeword) | always',
        '    wake_mode: str = os.environ.get("AURA_VOICE_WAKE_MODE", "always")  # always (hands-free) | smart (visual-gaze+wakeword)',
    ),
    (
        '                self.wfile.write(body)',
        '                try:\n                    self.wfile.write(body)\n                except (BrokenPipeError, ConnectionResetError):\n                    pass',
    ),
]
for old, new in vs_replacements:
    if new not in vs and old in vs:
        vs = vs.replace(old, new, 1)

if vs != orig_vs:
    p_vs.write_text(vs, encoding='utf-8')
    print('VOICE_SERVICE_PATCHED')
else:
    print('VOICE_SERVICE_UNCHANGED')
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

    print("[1/5] Backing up capture.py & voice_service.py...")
    run("mkdir -p /opt/aura_x5/backups/pre-voice-hpf && cp -n /opt/aura_x5/services/voice/capture.py /opt/aura_x5/backups/pre-voice-hpf/ && cp -n /opt/aura_x5/services/voice/voice_service.py /opt/aura_x5/backups/pre-voice-hpf/ || true")

    print("[2/5] Applying 260Hz VoiceBandHPF + always-on voice patch...")
    sftp = ssh.open_sftp()
    with sftp.open("/tmp/patch_voice_hpf.py", "w") as f:
        f.write(REMOTE_PATCH)
    sftp.close()
    print("   ", run("python3 /tmp/patch_voice_hpf.py && rm -f /tmp/patch_voice_hpf.py"))

    print("[3/5] Compiling & verifying VoiceBandHPF attenuation math on board...")
    run("python3 -m py_compile /opt/aura_x5/services/voice/capture.py /opt/aura_x5/services/voice/voice_service.py")
    hpf_check = run(r"""python3 -c "
import math, sys
sys.path.insert(0, '/opt/aura_x5/services/voice')
from capture import VoiceBandHPF
for freq in (80, 140, 1000):
    f = VoiceBandHPF(260.0, 16000)
    sig = [math.sin(2*math.pi*freq*i/16000.0) for i in range(3200)]
    f.rms(sig[:1600])  # settle
    r = f.rms(sig[1600:])
    db = 20*math.log10(max(r / (1/math.sqrt(2)), 1e-6))
    print(f'{freq}Hz gain={db:.1f}dB')
" """)
    print("   ", hpf_check.replace("\n", " | "))

    print("[4/5] Restarting aura-voice.service...")
    run("systemctl restart aura-voice.service")
    time.sleep(5.0)

    print("[5/5] Verifying live /status & services...")
    services = run("systemctl is-active aura-x5-hdmi aura-dsh aura-local-memory aura-x5-llm aura-voice aura-gesture")
    status_raw = run("curl -fsS --max-time 5 http://127.0.0.1:18081/status")
    st = json.loads(status_raw).get("voice") or {}
    print("Services:", services.replace("\n", ", "))
    print("Voice live:", {k: st.get(k) for k in ("state", "muted", "wake_mode", "volume", "gain", "floor_raw")})
    print("Spectrum:", {k: (st.get("spectrum") or {}).get(k) for k in ("rms", "db", "peak_hz", "speaking")})
    ssh.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

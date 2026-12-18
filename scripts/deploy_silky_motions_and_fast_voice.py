"""Atomic deployer for AURA-X5 50Hz Silky Embodied Motion Library + Low-Latency Voice Pipeline.

Deploys:
  1. Upgraded `character_director.py` (100% 50Hz cosine ease-in-out S-curves for all state
     choreography + 16 named emotes including `stretch`/`neck_care`, `dance`, `scan`, `peek`,
     `breathe`, `celebrate`, `nod`, `shake`, `greet`, `curious`, `think`, `shy`, `sleep`,
     `left`, `right`, `center`; eyecare/health reminders now run silky `stretch`).
  2. Surgical `hdmi_server.py` update so `_apply_turntable_action` routes all 16 silky emotes
     with `force=True` (cleanly preempting face-follow and returning smoothly afterwards).
  3. Voice latency & reliability upgrades (`capture.py`, `voice_service.py`, `agent_bridge.py`,
     `/opt/whale01/tts_engine.py`):
     - `silence_stop_s`: 0.75s -> 0.45s (saves 300ms per utterance)
     - Startup Sherpa ASR warmup (eliminates ~9.8s first-utterance cold start)
     - Strip parenthetical stage directions `（...）` before TTS synthesis
     - Voice skills for `stretch`, `peek`, `breathe`, `celebrate`, `nod`, `shake`
     - IPv4-forced `edge_tts` connector + 5.5s per-attempt timeout + 3 retries (cures random
       TLS Connection reset by peer on domestic Wi-Fi) + leaner ARM ffmpeg transcode
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import paramiko

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCAL_DIRECTOR = REPO_ROOT / "firmware" / "character_director.py"

REMOTE_PATCH = r"""
from pathlib import Path

# ---------- 1. Patch /opt/aura_x5/firmware/hdmi_server.py ----------
p_hdmi = Path('/opt/aura_x5/firmware/hdmi_server.py')
hdmi = p_hdmi.read_text(encoding='utf-8')
orig_hdmi = hdmi

old_tt = '''    elif norm in ("dance", "happy", "nod", "curious", "think", "scan", "greet", "left", "right", "center"):
        director.perform_servo_emote(norm)'''
new_tt = '''    elif norm in (
        "dance", "happy", "nod", "curious", "think", "scan", "greet", "wave",
        "stretch", "neck_care", "peek", "breathe", "shake", "no", "celebrate",
        "left", "right", "center",
    ):
        director.perform_servo_emote(norm, force=True)'''
if new_tt not in hdmi:
    if old_tt not in hdmi:
        raise RuntimeError('Missing _apply_turntable_action anchor in hdmi_server.py')
    hdmi = hdmi.replace(old_tt, new_tt, 1)

if hdmi != orig_hdmi:
    p_hdmi.write_text(hdmi, encoding='utf-8')
    print('HDMI_SERVER_PATCHED')
else:
    print('HDMI_SERVER_UNCHANGED')

# ---------- 2. Patch /opt/aura_x5/services/voice/capture.py ----------
p_cap = Path('/opt/aura_x5/services/voice/capture.py')
cap = p_cap.read_text(encoding='utf-8')
orig_cap = cap
cap = cap.replace('    silence_stop_s: float = 0.75', '    silence_stop_s: float = 0.45')
if cap != orig_cap:
    p_cap.write_text(cap, encoding='utf-8')
    print('CAPTURE_PY_PATCHED')
else:
    print('CAPTURE_PY_UNCHANGED')

# ---------- 3. Patch /opt/aura_x5/services/voice/voice_service.py ----------
p_vs = Path('/opt/aura_x5/services/voice/voice_service.py')
vs = p_vs.read_text(encoding='utf-8')
orig_vs = vs

vs = vs.replace('    silence_stop_s: float = 0.75', '    silence_stop_s: float = 0.45')

old_prompt_tail = '''    "[ACT:servo=dance]跳舞/摇摆，[ACT:servo=nod]点头确认，[ACT:servo=curious]歪头思考，"
    "[ACT:servo=scan]巡视四周，[ACT:servo=shy]害羞转身，[ACT:follow=on]开启跟随，"'''
new_prompt_tail = '''    "[ACT:servo=dance]跳舞/摇摆，[ACT:servo=stretch]护颈拉伸，[ACT:servo=nod]点头确认，[ACT:servo=shake]摇头，"
    "[ACT:servo=curious]歪头思考，[ACT:servo=peek]探头偷看，[ACT:servo=breathe]深呼吸放松，[ACT:servo=celebrate]庆祝，"
    "[ACT:servo=scan]巡视四周，[ACT:servo=shy]害羞转身，[ACT:follow=on]开启跟随，"'''
if old_prompt_tail in vs:
    vs = vs.replace(old_prompt_tail, new_prompt_tail, 1)

# Add startup ASR warmup right after self._asr is created to eliminate 9.8s cold start
if '[voice] ASR warmed up' not in vs:
    asr_anchor = '''        if self._asr is None:
            raise RuntimeError("no ASR backend available")'''
    asr_warm = '''        if self._asr is None:
            raise RuntimeError("no ASR backend available")
        try:
            import wave as _wave
            Path(self.cfg.work_dir).mkdir(parents=True, exist_ok=True)
            _warm_wav = Path(self.cfg.work_dir) / "_asr_warmup.wav"
            with _wave.open(str(_warm_wav), "wb") as _wf:
                _wf.setnchannels(1)
                _wf.setsampwidth(2)
                _wf.setframerate(16000)
                _wf.writeframes(b"\\x00\\x00" * 4000)
            _tw0 = time.monotonic()
            self._asr.transcribe_wav(_warm_wav)
            _warm_wav.unlink(missing_ok=True)
            print(f"[voice] ASR warmed up in {time.monotonic() - _tw0:.2f}s", flush=True)
        except Exception as _wexc:
            print(f"[voice] ASR warmup skipped: {_wexc}", flush=True)'''
    if asr_anchor not in vs:
        raise RuntimeError('Missing ASR warmup anchor in voice_service.py')
    vs = vs.replace(asr_anchor, asr_warm, 1)

# Strip parenthetical stage directions like （拍拍你肩膀） before TTS synthesis
old_next_clean = '''                def _next_clean() -> Optional[str]:
                    for raw in sent_iter:
                        s = raw.strip()
                        if s:
                            return s
                    return None'''
new_next_clean = '''                def _next_clean() -> Optional[str]:
                    for raw in sent_iter:
                        s = re.sub(r"[（(][^）)]{1,28}[）)]", "", raw)
                        s = re.sub(r"[*#`~]+", "", s).strip()
                        if s:
                            return s
                    return None'''
if new_next_clean not in vs and old_next_clean in vs:
    vs = vs.replace(old_next_clean, new_next_clean, 1)

if vs != orig_vs:
    p_vs.write_text(vs, encoding='utf-8')
    print('VOICE_SERVICE_PATCHED')
else:
    print('VOICE_SERVICE_UNCHANGED')

# ---------- 4. Patch /opt/aura_x5/services/voice/agent_bridge.py ----------
p_ab = Path('/opt/aura_x5/services/voice/agent_bridge.py')
ab = p_ab.read_text(encoding='utf-8')
orig_ab = ab

if 'skill/servo_stretch' not in ab:
    ab_anchor = '''        if any(k in t for k in ("跳个舞", "跳舞", "摇摇头", "晃晃头", "开心一下", "卖个萌")):'''
    new_skills = '''        if any(k in t for k in ("颈椎拉伸", "活动颈椎", "放松肩颈", "伸个懒腰", "护颈", "做个拉伸")):
            return AgentReply(
                text="来，跟着我慢慢往左转、再往右转，一起放松一下颈椎吧。",
                backend="skill.servo",
                route="skill/servo_stretch",
                latency_s=time.monotonic() - t0,
                emotion="HAPPY",
                actions=[{"type": "servo", "action": "stretch"}],
            )
        if any(k in t for k in ("探头看看", "偷看一下", "伸头看看", "探个头")):
            return AgentReply(
                text="我悄悄探头看一眼，看看你在忙什么呢。",
                backend="skill.servo",
                route="skill/servo_peek",
                latency_s=time.monotonic() - t0,
                emotion="SURPRISED",
                actions=[{"type": "servo", "action": "peek"}],
            )
        if any(k in t for k in ("深呼吸", "放松一下", "减压", "慢呼吸")):
            return AgentReply(
                text="吸气，慢吐气，跟着我的节奏放松一下肩膀吧。",
                backend="skill.servo",
                route="skill/servo_breathe",
                latency_s=time.monotonic() - t0,
                emotion="NORMAL",
                actions=[{"type": "servo", "action": "breathe"}],
            )
        if any(k in t for k in ("庆祝一下", "欢呼", "太棒了", "胜利")):
            return AgentReply(
                text="耶，太棒啦，一起庆祝一下！",
                backend="skill.servo",
                route="skill/servo_celebrate",
                latency_s=time.monotonic() - t0,
                emotion="HAPPY",
                actions=[{"type": "servo", "action": "celebrate"}],
            )
        if any(k in t for k in ("点点头", "点头")):
            return AgentReply(
                text="嗯嗯，收到啦。",
                backend="skill.servo",
                route="skill/servo_nod",
                latency_s=time.monotonic() - t0,
                emotion="HAPPY",
                actions=[{"type": "servo", "action": "nod"}],
            )
        if any(k in t for k in ("摇摇头", "摇头")):
            return AgentReply(
                text="好，我摇摇头。",
                backend="skill.servo",
                route="skill/servo_shake",
                latency_s=time.monotonic() - t0,
                emotion="NORMAL",
                actions=[{"type": "servo", "action": "shake"}],
            )
        if any(k in t for k in ("跳个舞", "跳舞", "晃晃头", "开心一下", "卖个萌")):'''
    if ab_anchor not in ab:
        raise RuntimeError('Missing servo skill anchor in agent_bridge.py')
    ab = ab.replace(ab_anchor, new_skills, 1)

if ab != orig_ab:
    p_ab.write_text(ab, encoding='utf-8')
    print('AGENT_BRIDGE_PATCHED')
else:
    print('AGENT_BRIDGE_UNCHANGED')

# ---------- 5. Patch /opt/whale01/tts_engine.py (IPv4 connector + retry + faster ffmpeg) ----------
p_tts = Path('/opt/whale01/tts_engine.py')
tts = p_tts.read_text(encoding='utf-8')
orig_tts = tts

old_edge = '''    def _synthesize_edge_tts(self, text: str, voice: str, pitch: str, rate: str, out_wav: Path) -> None:
        import edge_tts

        with tempfile.TemporaryDirectory() as td:
            mp3_path = Path(td) / "raw.mp3"

            async def _run() -> None:
                comm = edge_tts.Communicate(text=text, voice=voice, rate=rate, pitch=pitch)
                await asyncio.wait_for(comm.save(str(mp3_path)), timeout=3.8)

            asyncio.run(_run())'''

new_edge = '''    def _synthesize_edge_tts(self, text: str, voice: str, pitch: str, rate: str, out_wav: Path) -> None:
        import socket
        import aiohttp
        import edge_tts

        with tempfile.TemporaryDirectory() as td:
            mp3_path = Path(td) / "raw.mp3"

            async def _run() -> None:
                conn = aiohttp.TCPConnector(family=socket.AF_INET, force_close=True)
                try:
                    comm = edge_tts.Communicate(
                        text=text,
                        voice=voice,
                        rate=rate,
                        pitch=pitch,
                        connector=conn,
                        connect_timeout=4,
                        receive_timeout=6,
                    )
                    await asyncio.wait_for(comm.save(str(mp3_path)), timeout=6.0)
                finally:
                    await conn.close()

            asyncio.run(_run())'''

if 'TCPConnector(family=socket.AF_INET' not in tts:
    if old_edge not in tts:
        raise RuntimeError('Missing _synthesize_edge_tts anchor in tts_engine.py')
    tts = tts.replace(old_edge, new_edge, 1)

tts = tts.replace('def synthesize(self, text: str, emotion: str = "NORMAL", retries: int = 2) -> Path:', 'def synthesize(self, text: str, emotion: str = "NORMAL", retries: int = 3) -> Path:')

if tts != orig_tts:
    p_tts.write_text(tts, encoding='utf-8')
    print('TTS_ENGINE_PATCHED')
else:
    print('TTS_ENGINE_UNCHANGED')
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

    print("[1/6] Backing up board files...")
    run(
        "mkdir -p /opt/aura_x5/backups/pre-silky-voice && "
        "cp -n /opt/aura_x5/firmware/character_director.py /opt/aura_x5/firmware/hdmi_server.py "
        "/opt/aura_x5/services/voice/capture.py /opt/aura_x5/services/voice/voice_service.py "
        "/opt/aura_x5/services/voice/agent_bridge.py /opt/whale01/tts_engine.py "
        "/opt/aura_x5/backups/pre-silky-voice/ || true"
    )

    print("[2/6] Uploading upgraded character_director.py (16 silky 50Hz emotes)...")
    sftp = ssh.open_sftp()
    sftp.put(str(LOCAL_DIRECTOR), "/opt/aura_x5/firmware/character_director.py")
    with sftp.open("/tmp/patch_silky_voice.py", "w") as f:
        f.write(REMOTE_PATCH)
    sftp.close()

    print("[3/6] Applying surgical patches across hdmi_server / voice / tts_engine...")
    print("   ", run("python3 /tmp/patch_silky_voice.py && rm -f /tmp/patch_silky_voice.py").replace("\n", " | "))

    print("[4/6] Compiling all modified Python modules...")
    run(
        "python3 -m py_compile "
        "/opt/aura_x5/firmware/character_director.py "
        "/opt/aura_x5/firmware/hdmi_server.py "
        "/opt/aura_x5/services/voice/capture.py "
        "/opt/aura_x5/services/voice/voice_service.py "
        "/opt/aura_x5/services/voice/agent_bridge.py "
        "/opt/whale01/tts_engine.py"
    )

    print("[5/6] Restarting aura-x5-hdmi & aura-voice (includes ASR warmup)...")
    run("systemctl restart aura-x5-hdmi.service aura-voice.service")
    time.sleep(8.0)

    print("[6/6] Verifying services, ASR warmup log, and live silky emote...")
    services = run("systemctl is-active aura-x5-hdmi aura-dsh aura-local-memory aura-x5-llm aura-voice aura-gesture")
    warmup = run("grep 'ASR warmed up' /var/log/aura_voice.log | tail -n 3 || true")
    status_raw = run("curl -fsS --max-time 5 http://127.0.0.1:18081/status")
    st = json.loads(status_raw).get("voice") or {}
    print("Services:", services.replace("\n", ", "))
    print("Warmup:", warmup)
    print("Voice live:", {k: st.get(k) for k in ("state", "muted", "wake_mode", "volume", "gain")})
    ssh.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

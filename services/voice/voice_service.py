"""Full low-latency voice interaction service for AURA-X5.

Pipeline:
    INMP441 (left ch0) -> Adaptive VAD -> SenseVoice ASR -> Unified AgentRouter (streaming)
        -> Pipelined Sentence TTS -> ES8326 (HPL+HPR) -> LM386 Speaker
        + Fixed EchoAwareBargeIn + SoundFX + Cross-process EventBus + Local Control HTTP API.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

WHALE_DIR = "/opt/whale01"
if WHALE_DIR not in sys.path and os.path.isdir(WHALE_DIR):
    sys.path.insert(0, WHALE_DIR)

from agent_bridge import AgentRouter, split_complete_sentences
from audio_io import (
    CAPTURE_DEVICE,
    PLAYBACK_DEVICE,
    VOLUME_DEFAULT,
    VOLUME_MAX,
    VOLUME_MIN,
    AlsaMixer,
    SpeakerGate,
    ensure_speaker_route,
    persist_alsa_state,
    set_speaker_volume,
)
from capture import EchoAwareBargeIn, StreamingVAD, VadConfig, calibrate_gain
from event_bus import BUS
from sound_fx import SoundFX

DEFAULT_SYSTEM_PROMPT = ""  # Managed centrally by board-resident dsh plugin (dsh_plugin/aura-board-brain)

NOISE_ONLY_RE = re.compile(r"^[\s，。！？,.!?;；：:、~～\-—·…\"'“”‘’嗯啊哦呃唔唉哈呀呢吧嘛]+$")
WAKE_KEYWORDS = (
    "小星", "你好", "嗨", "哈喽", "在吗", "听得到", "听见",
    "帮我", "看看", "看一眼", "打开", "切到", "记住", "记一下",
    "跟着我", "看着我", "别跟着", "停止跟随", "跳个舞", "跳舞",
    "巡视", "左转", "右转", "转回来", "回正", "几点", "日历", "日程",
    "音量", "大声", "小声", "休息", "睡觉", "晚安", "批准", "同意", "拒绝",
)


def is_meaningful_speech(text: str) -> bool:
    clean = (text or "").strip()
    if not clean or NOISE_ONLY_RE.match(clean):
        return False
    # Strip punctuation and check actual character length
    core = re.sub(r"[\s，。！？,.!?;；：:、~～\-—·…\"'“”‘’]", "", clean)
    return len(core) >= 2

EMOTION_HINTS = (
    (("哈哈", "开心", "太棒", "喜欢", "谢谢", "爱你", "加油", "完成"), "HAPPY"),
    (("哇", "真的吗", "居然", "没想到", "厉害"), "SURPRISED"),
    (("困", "累", "晚安", "睡", "眯一会儿"), "SLEEPING"),
    (("难过", "伤心", "烦", "糟"), "SAD"),
)


def emotion_from_text(text: str) -> str:
    for keys, emotion in EMOTION_HINTS:
        if any(k in text for k in keys):
            return emotion
    return "NORMAL"


def _tts_emotion(emotion: str) -> str:
    mapping = {
        "HAPPY": "HAPPY",
        "SURPRISED": "SURPRISED",
        "SLEEPING": "SLEEPY",
        "SAD": "TEARY",
    }
    return mapping.get(emotion, "NORMAL")


@dataclass
class VoiceConfig:
    asr_backend: str = "sherpa_offline"
    voice_profile: str = "deepseek_chan"
    volume: int = VOLUME_DEFAULT
    idle_timeout_s: float = 12.0
    max_record_s: float = 22.0
    silence_stop_s: float = 1.15
    gain: float | None = None  # None -> auto-calibrate from measured room noise floor
    barge_in: bool = True
    sfx: bool = True
    wake_mode: str = os.environ.get("AURA_VOICE_WAKE_MODE", "smart")  # smart (visual-gaze+wakeword) | always
    hot_window_s: float = 28.0
    control_port: int = int(os.environ.get("AURA_VOICE_PORT", "18081"))
    work_dir: str = "/tmp/aura_voice"
    system_prompt: str = DEFAULT_SYSTEM_PROMPT


class VoiceService:
    """Owns the continuous capture -> understand -> stream-speak loop and external control API."""

    def __init__(self, config: VoiceConfig | None = None):
        self.cfg = config or VoiceConfig()
        self.bus = BUS
        self.state = "IDLE"
        self.muted = False
        self._running = False
        self._stopping = False
        self._thread: Optional[threading.Thread] = None
        self._http_server: Optional[ThreadingHTTPServer] = None
        self._commands: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self._interrupt = threading.Event()
        self._wake = threading.Event()
        self._speak_lock = threading.Lock()
        self._synth_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tts-synth")
        Path(self.cfg.work_dir).mkdir(parents=True, exist_ok=True)

        self._asr = None
        self._asr_name = "none"
        self._tts = None
        self._agent = AgentRouter(system_prompt=self.cfg.system_prompt)
        self._mixer = AlsaMixer()
        self._speaker_gate = SpeakerGate(self._mixer, volume=self.cfg.volume)
        self._sfx = SoundFX(device=PLAYBACK_DEVICE, enabled=self.cfg.sfx, speaker_gate=self._speaker_gate)
        self._gain = self.cfg.gain or 6.0
        self._floor_raw = 0.0
        self._vad: Any = None
        self._last_transcript = ""
        self._last_reply = ""
        self._last_energy_ts = 0.0
        self._last_emitted_energy = -1.0
        self._last_emitted_mode = ""
        self._convo_hot_until = 0.0
        self._servo_busy_until = 0.0

    # ---------------------------------------------------------------- setup
    def init_backends(self) -> Dict[str, Any]:
        from asr_engine import create_asr_backend

        self._asr_name, self._asr = create_asr_backend(self.cfg.asr_backend)
        if self._asr is None:
            raise RuntimeError("no ASR backend available")

        from tts_engine import WhaleTTSEngine

        self._tts = WhaleTTSEngine(profile=self.cfg.voice_profile, audio_device=PLAYBACK_DEVICE)
        route_info = ensure_speaker_route(self._mixer, volume=self.cfg.volume)
        self._speaker_gate.set_volume(int(route_info["volume"]))
        # Mute ES8326 headphone output when idle so LM386 does not amplify codec hiss or rail buzz.
        self._speaker_gate.mute_now()

        if self.cfg.gain is None:
            try:
                cal_gain, floor_m = calibrate_gain(device=CAPTURE_DEVICE)
                self._gain = cal_gain
                self._floor_raw = floor_m.raw_median
            except Exception as exc:
                print(f"[voice] floor calibration skipped: {exc}", flush=True)
                self._gain = 6.0
        else:
            self._gain = self.cfg.gain

        self._vad = StreamingVAD(
            gain=self._gain,
            device=CAPTURE_DEVICE,
            config=VadConfig(
                silence_stop_s=self.cfg.silence_stop_s,
                max_record_s=self.cfg.max_record_s,
                idle_timeout_s=self.cfg.idle_timeout_s,
            ),
        )

        report = {
            "asr": self._asr_name,
            "tts_profile": self._tts.profile.name,
            "tts_voice": self._tts.profile.voice,
            "tts_backend": self._tts.backend,
            "playback_device": PLAYBACK_DEVICE,
            "capture_device": CAPTURE_DEVICE,
            "agent_backends": self._agent.status(),
            "mixer": route_info["snapshot"],
            "vad": "StreamingVAD(left-ch0-adaptive)",
            "gain": round(self._gain, 2),
            "floor_raw": round(self._floor_raw, 5),
            "control_port": self.cfg.control_port,
        }
        self.bus.publish("voice.ready", report)
        return report

    def status_snapshot(self) -> Dict[str, Any]:
        return {
            "state": self.state,
            "muted": self.muted,
            "wake_mode": self.cfg.wake_mode,
            "hot_remaining_s": round(max(0.0, self._convo_hot_until - time.monotonic()), 1),
            "volume": self.cfg.volume,
            "profile": self.cfg.voice_profile,
            "barge_in": self.cfg.barge_in,
            "sfx": self._sfx.enabled,
            "gain": round(self._gain, 2),
            "floor_raw": round(self._floor_raw, 5),
            "last_transcript": self._last_transcript,
            "last_reply": self._last_reply,
            "agent_backends": self._agent.status(),
            "mixer": self._mixer.snapshot(),
        }

    # ---------------------------------------------------------------- state
    def _set_state(self, state: str, **extra: Any) -> None:
        if state == self.state and not extra:
            return
        prev, self.state = self.state, state
        self.bus.publish("voice.state", {"state": state, "prev": prev, **extra})

    def _is_servo_suppressed(self) -> bool:
        return time.monotonic() < self._servo_busy_until

    def mark_servo_motion(self, moving: bool, duration_s: float = 0.0) -> None:
        now = time.monotonic()
        if moving:
            span = max(0.35, min(8.0, float(duration_s) if duration_s > 0 else 1.2))
            self._servo_busy_until = max(self._servo_busy_until, now + span)
        else:
            # Keep a short 350ms settle tail after motion stops so motor coast-down never false-triggers VAD.
            self._servo_busy_until = max(now + 0.35, min(self._servo_busy_until, now + 0.35))

    def _emit_energy(self, energy: float, mode: str) -> None:
        now = time.monotonic()
        val = round(float(energy), 3)
        # Suppress repetitive idle zero-energy floods (previously spammed 7 HTTP POSTs/sec & bloated logs).
        if (
            val < 0.015
            and self._last_emitted_energy >= 0.0
            and self._last_emitted_energy < 0.015
            and mode == self._last_emitted_mode
        ):
            return
        if now - self._last_energy_ts < 0.16 and mode == self._last_emitted_mode and abs(val - self._last_emitted_energy) < 0.04:
            return
        self._last_energy_ts = now
        self._last_emitted_energy = val
        self._last_emitted_mode = mode
        self.bus.publish(
            "voice.energy",
            {"energy": val, "mode": mode},
            persist=False,
            forward=True,
        )

    # ---------------------------------------------------------------- commands
    def set_volume(self, value: int, *, persist: bool = False) -> Dict[str, Any]:
        clamped = self._speaker_gate.set_volume(int(value))
        self.cfg.volume = clamped
        if persist:
            res = set_speaker_volume(self._mixer, clamped)
            persist_alsa_state()
            self._speaker_gate.mute_now()
            snap = res["snapshot"]
        else:
            snap = self._mixer.snapshot()
        self.bus.publish("voice.volume", {"value": clamped, "snapshot": snap})
        return {"value": clamped, "snapshot": snap}

    def adjust_volume(self, delta: int) -> Dict[str, Any]:
        return self.set_volume(self.cfg.volume + int(delta), persist=False)

    def send_command(self, cmd: Dict[str, Any]) -> None:
        """Queue or apply a control command immediately when interruption is needed."""
        kind = cmd.get("cmd")
        if kind in ("stop", "mute", "say", "ask", "wake"):
            # Interrupt current listening/speaking promptly so touch/gesture feels instant.
            self._interrupt.set()
        if kind == "mute":
            self.muted = True
            self.bus.publish("voice.mute", {"muted": True})
            return
        if kind == "unmute":
            self.muted = False
            self.bus.publish("voice.mute", {"muted": False})
            return
        if kind == "stop":
            self.bus.publish("voice.stop", {"source": cmd.get("source", "api")})
            self._sfx.play("stop")
            return
        if kind == "volume":
            self.set_volume(int(cmd.get("value", self.cfg.volume)), persist=bool(cmd.get("persist", False)))
            return
        if kind == "volume_delta":
            self.adjust_volume(int(cmd.get("delta", 0)))
            return
        if kind == "sfx":
            self._sfx.play(str(cmd.get("name", "gesture")))
            return
        if kind == "profile" and self._tts is not None:
            prof = str(cmd.get("profile", "")).strip()
            if prof:
                from tts_engine import WhaleTTSEngine

                self._tts = WhaleTTSEngine(profile=prof, audio_device=PLAYBACK_DEVICE)
                self.cfg.voice_profile = prof
                self.bus.publish("voice.profile", {"profile": prof, "voice": self._tts.profile.voice})
            return
        self._commands.put(cmd)

    def _drain_commands(self) -> None:
        while True:
            try:
                cmd = self._commands.get_nowait()
            except queue.Empty:
                return
            kind = cmd.get("cmd")
            if kind == "say":
                self.speak_text(
                    str(cmd.get("text", "")),
                    emotion=str(cmd.get("emotion", "NORMAL")),
                    source=str(cmd.get("source", "agent")),
                )
            elif kind == "ask":
                user_text = str(cmd.get("text", "")).strip()
                if user_text:
                    self._handle_utterance_text(user_text, source=str(cmd.get("source", "touch")))
            elif kind == "wake":
                self._sfx.play("wake")
                self._wake.set()
                self._convo_hot_until = time.monotonic() + 15.0
                self.bus.publish("voice.wake", {"source": cmd.get("source", "gesture")})

    # ---------------------------------------------------------------- streaming TTS playback
    def _play_sentence_stream(
        self,
        sentences: Iterable[str],
        emotion: str = "NORMAL",
        source: str = "voice",
    ) -> tuple[bool, float]:
        """Pipelined sentence TTS: synthesize next sentence while current sentence plays."""
        if self._tts is None:
            return False, 0.0
        tts_emo = _tts_emotion(emotion)

        with self._speak_lock:
            self._interrupt.clear()
            self._set_state("SPEAKING", source=source, emotion=emotion)
            monitor: Optional[EchoAwareBargeIn] = None
            interrupted = False
            total_played = 0.0
            t_start = time.monotonic()
            self._speaker_gate.acquire()

            if self.cfg.barge_in:
                monitor = EchoAwareBargeIn(
                    self._interrupt,
                    gain=self._gain,
                    device=CAPTURE_DEVICE,
                    is_suppressed=self._is_servo_suppressed,
                )
                monitor.start()

            try:
                sent_iter = iter(sentences)
                next_future = None
                next_text = ""

                def _next_clean() -> Optional[str]:
                    for raw in sent_iter:
                        s = raw.strip()
                        if s:
                            return s
                    return None

                first = _next_clean()
                if first is None:
                    return False, 0.0
                next_text = first
                next_future = self._synth_pool.submit(self._tts.synthesize, first, tts_emo)

                while next_future is not None:
                    if self._interrupt.is_set() or self._stopping:
                        interrupted = True
                        break
                    cur_future, cur_text = next_future, next_text
                    upcoming = _next_clean()
                    if upcoming is not None and not self._interrupt.is_set():
                        next_text = upcoming
                        next_future = self._synth_pool.submit(self._tts.synthesize, upcoming, tts_emo)
                    else:
                        next_future = None
                        next_text = ""

                    wav = cur_future.result(timeout=20.0)
                    if self._interrupt.is_set() or self._stopping:
                        interrupted = True
                        break

                    played_s, cut = self._tts.play_wav(
                        wav,
                        interrupt_event=self._interrupt,
                        on_frame=lambda _el, _pr, en: self._emit_energy(en, "speaking"),
                    )
                    total_played += played_s
                    if cut:
                        interrupted = True
                        break
            except Exception as exc:  # noqa: BLE001
                self.bus.publish("voice.error", {"stage": "tts", "error": f"{type(exc).__name__}: {exc}"})
            finally:
                if monitor is not None:
                    monitor.stop()
                self._speaker_gate.release()
                self._emit_energy(0.0, "idle")
                self._set_state("IDLE")

            return interrupted, round(time.monotonic() - t_start, 2)

    def speak_text(self, text: str, emotion: str = "NORMAL", source: str = "voice") -> bool:
        clean = (text or "").strip()
        if not clean:
            return False
        self._last_reply = clean
        sents, rem = split_complete_sentences(clean, min_chars=6)
        if rem.strip():
            sents.append(rem.strip())
        interrupted, total_s = self._play_sentence_stream(sents or [clean], emotion=emotion, source=source)
        self.bus.publish(
            "voice.tts",
            {
                "text": clean,
                "emotion": emotion,
                "total_s": total_s,
                "interrupted": interrupted,
                "source": source,
                "streaming": len(sents) > 1,
            },
        )
        return interrupted

    # ---------------------------------------------------------------- single turn
    def _listen_once(self) -> Optional[Path]:
        wav = Path(self.cfg.work_dir) / f"utt_{int(time.time() * 1000)}.wav"
        hot = time.monotonic() < self._convo_hot_until
        self._set_state("LISTENING", hot=hot)

        def on_start() -> None:
            self.bus.publish("voice.speech_start", {})

        ok = self._vad.record(
            wav,
            on_speech_start=on_start,
            on_level=lambda norm, spk: self._emit_energy(norm, "listening" if spk else "ambient"),
            should_abort=lambda: self._interrupt.is_set() or self._stopping or self.muted,
            idle_timeout_s=8.0 if hot else self.cfg.idle_timeout_s,
            is_suppressed=self._is_servo_suppressed,
        )
        diag = {
            "floor": round(self._vad.last_floor, 5),
            "onset": round(self._vad.last_onset, 5),
            "peak": round(self._vad.last_peak, 5),
            "peak_over_floor": round(self._vad.last_peak_ratio, 1),
            "exit": self._vad.last_exit,
        }
        if not ok or not wav.exists():
            self._set_state("IDLE", reason="no_speech", **diag)
            return None
        self.bus.publish("voice.utterance", diag)
        return wav

    def _report_whitebox(self, kind: str, summary: str, *, status: str = "ok", detail: Optional[Dict[str, Any]] = None) -> None:
        try:
            self._agent.hub._post_json(
                "/api/agent/event",
                {
                    "agent": "voice_pipeline",
                    "kind": kind,
                    "summary": summary,
                    "status": status,
                    "detail": detail or {},
                },
                timeout=1.0,
            )
        except Exception:
            pass

    def _understand(self, wav: Path) -> Optional[str]:
        self._set_state("THINKING", stage="asr")
        t0 = time.monotonic()
        text = (self._asr.transcribe_wav(wav) or "").strip()
        asr_s = round(time.monotonic() - t0, 2)
        try:
            wav.unlink(missing_ok=True)
        except OSError:
            pass
        if not is_meaningful_speech(text):
            self.bus.publish("voice.transcript", {"text": text, "asr_s": asr_s, "rejected": "noise_or_short"})
            self._report_whitebox(
                "voice_gate",
                f"语音被过滤 (noise_or_short, ASR={asr_s}s): '{text}'",
                status="skipped",
                detail={"transcript": text, "asr_s": asr_s, "reason": "noise_or_short"},
            )
            self._set_state("IDLE", reason="noise_rejected")
            return None
        if not self._passes_attention_gate(text):
            self.bus.publish("voice.transcript", {"text": text, "asr_s": asr_s, "rejected": "unaddressed_ambient"})
            self._report_whitebox(
                "voice_gate",
                f"语音被唤醒/凝视门控拦截 (ASR={asr_s}s): '{text}'",
                status="blocked",
                detail={"transcript": text, "asr_s": asr_s, "reason": "unaddressed_ambient", "wake_mode": self.cfg.wake_mode},
            )
            self._set_state("IDLE", reason="ambient_ignored")
            return None
        self._last_transcript = text
        self.bus.publish("voice.transcript", {"text": text, "asr_s": asr_s})
        self._report_whitebox(
            "voice_transcript",
            f"ASR 识别通过 ({asr_s}s): {text}",
            status="ok",
            detail={"transcript": text, "asr_s": asr_s, "wake_mode": self.cfg.wake_mode},
        )
        return text

    def _passes_attention_gate(self, text: str) -> bool:
        """Edge visual-gaze + wake-word attention gate to prevent interrupting side conversations."""
        if self.cfg.wake_mode == "always":
            return True
        if time.monotonic() < self._convo_hot_until:
            return True
        if any(k in text for k in WAKE_KEYWORDS):
            return True
        # Visual gaze gate: if on-board YuNet confirms the user is facing the robot, allow natural speech (>=3 chars)
        core = re.sub(r"[\s，。！？,.!?;；：:、~～\-—·…\"'“”‘’]", "", text)
        if len(core) >= 3:
            fstate = self._agent.hub.get_follow_status()
            tr = fstate.get("tracker") or {}
            cam = fstate.get("camera") or {}
            if tr.get("state") == "locked" and not fstate.get("target_lost", True):
                return True
            # If camera is offline/unavailable, stay responsive so voice still works standalone
            if not cam.get("streaming", False):
                return True
        return False

    def _handle_utterance_text(self, text: str, source: str = "voice") -> bool:
        """Stream from unified AgentRouter directly into pipelined sentence TTS."""
        self._set_state("THINKING", stage="agent", text=text)
        reply_holder: Dict[str, Any] = {}
        stream_error: list[str] = []

        def sentence_gen() -> Iterable[str]:
            try:
                for item in self._agent.ask_stream(text):
                    ev = item.get("event")
                    if ev == "sentence":
                        if item.get("local_only"):
                            reply_holder["local_only"] = True
                        yield item["text"]
                    elif ev == "done":
                        reply = item["reply"]
                        reply_holder["reply"] = reply
                        self._last_reply = "已在本机播报日历" if reply_holder.get("local_only") else reply.text
                        self.bus.publish("voice.reply", {**reply.to_dict(), "text": self._last_reply})
            except Exception as exc:  # noqa: BLE001
                stream_error.append(f"{type(exc).__name__}: {exc}")
                self.bus.publish("voice.error", {"stage": "agent", "error": stream_error[-1]})

        # Peek first sentence so we can infer emotion before starting playback.
        gen = iter(sentence_gen())
        try:
            first_sent = next(gen)
        except StopIteration:
            self._set_state("IDLE", reason="agent_empty")
            return False

        emo = emotion_from_text(first_sent)
        if "reply" in reply_holder and reply_holder["reply"].emotion != "NORMAL":
            emo = reply_holder["reply"].emotion

        def chained() -> Iterable[str]:
            yield first_sent
            yield from gen

        interrupted, total_s = self._play_sentence_stream(chained(), emotion=emo, source=source)
        full_text = "已在本机播报日历" if reply_holder.get("local_only") else self._last_reply if "reply" in reply_holder else first_sent
        self.bus.publish(
            "voice.tts",
            {
                "text": full_text,
                "emotion": emo,
                "total_s": total_s,
                "interrupted": interrupted,
                "source": source,
                "streaming": True,
            },
        )
        self._convo_hot_until = time.monotonic() + self.cfg.hot_window_s
        if interrupted:
            self.bus.publish("voice.barge_in", {})
            self._wake.set()
        return interrupted

    # ---------------------------------------------------------------- control HTTP API
    def _start_control_http(self) -> None:
        svc = self

        class ControlHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send(self, code: int, data: Dict[str, Any]) -> None:
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self) -> Dict[str, Any]:
                size = int(self.headers.get("Content-Length", "0"))
                if size <= 0 or size > 16384:
                    return {}
                raw = self.rfile.read(size)
                return json.loads(raw.decode("utf-8"))

            def do_GET(self) -> None:
                if self.path.startswith("/status"):
                    self._send(200, {"ok": True, "voice": svc.status_snapshot()})
                else:
                    self._send(404, {"ok": False, "error": "not_found"})

            def do_POST(self) -> None:
                try:
                    payload = self._read_json()
                except Exception:
                    self._send(400, {"ok": False, "error": "invalid_json"})
                    return

                if self.path == "/say":
                    text = str(payload.get("text", "")).strip()
                    if not text:
                        self._send(400, {"ok": False, "error": "empty_text"})
                        return
                    svc.send_command({
                        "cmd": "say",
                        "text": text,
                        "emotion": payload.get("emotion", emotion_from_text(text)),
                        "source": payload.get("source", "api"),
                    })
                    self._send(200, {"ok": True, "queued": "say"})
                elif self.path == "/ask":
                    text = str(payload.get("text", "")).strip()
                    if not text:
                        self._send(400, {"ok": False, "error": "empty_text"})
                        return
                    svc.send_command({"cmd": "ask", "text": text, "source": payload.get("source", "api")})
                    self._send(200, {"ok": True, "queued": "ask"})
                elif self.path == "/stop":
                    svc.send_command({"cmd": "stop", "source": payload.get("source", "api")})
                    self._send(200, {"ok": True, "state": svc.state})
                elif self.path == "/mute":
                    muted = bool(payload.get("muted", not svc.muted))
                    svc.send_command({"cmd": "mute" if muted else "unmute"})
                    self._send(200, {"ok": True, "muted": svc.muted})
                elif self.path == "/volume":
                    if "delta" in payload:
                        res = svc.adjust_volume(int(payload["delta"]))
                    else:
                        res = svc.set_volume(int(payload.get("value", svc.cfg.volume)), persist=bool(payload.get("persist", False)))
                    self._send(200, {"ok": True, **res})
                elif self.path == "/wake":
                    svc.send_command({"cmd": "wake", "source": payload.get("source", "api")})
                    self._send(200, {"ok": True, "woken": True})
                elif self.path == "/sfx":
                    svc.send_command({"cmd": "sfx", "name": payload.get("name", "gesture")})
                    self._send(200, {"ok": True})
                elif self.path == "/profile":
                    svc.send_command({"cmd": "profile", "profile": payload.get("profile", "")})
                    self._send(200, {"ok": True, "profile": svc.cfg.voice_profile})
                elif self.path == "/mode":
                    mode = str(payload.get("wake_mode", "")).strip().lower()
                    if mode in ("smart", "always"):
                        svc.cfg.wake_mode = mode
                        self._send(200, {"ok": True, "wake_mode": svc.cfg.wake_mode})
                    else:
                        self._send(400, {"ok": False, "error": "wake_mode must be smart or always"})
                elif self.path == "/servo_motion":
                    svc.mark_servo_motion(
                        moving=bool(payload.get("moving", False)),
                        duration_s=float(payload.get("duration_s", 0.0) or 0.0),
                    )
                    self._send(200, {"ok": True, "suppressed": svc._is_servo_suppressed()})
                else:
                    self._send(404, {"ok": False, "error": "not_found"})

        try:
            srv = ThreadingHTTPServer(("127.0.0.1", self.cfg.control_port), ControlHandler)
            self._http_server = srv
            threading.Thread(target=srv.serve_forever, name="voice-http", daemon=True).start()
        except OSError as exc:
            print(f"[voice] control HTTP failed on :{self.cfg.control_port}: {exc}", flush=True)

    # ---------------------------------------------------------------- loop
    def _run(self) -> None:
        while self._running:
            self._drain_commands()
            if self.muted:
                time.sleep(0.15)
                continue
            self._interrupt.clear()

            wav = self._listen_once()
            if wav is None:
                self._drain_commands()
                continue

            text = self._understand(wav)
            if text is None:
                continue

            self._handle_utterance_text(text, source="voice")

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stopping = False
        self._start_control_http()
        self._thread = threading.Thread(target=self._run, name="voice-loop", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        self._stopping = True
        self._interrupt.set()
        if self._http_server is not None:
            self._http_server.shutdown()
            self._http_server.server_close()
            self._http_server = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
        self._agent.close()
        self._synth_pool.shutdown(wait=False)


def main() -> int:
    parser = argparse.ArgumentParser(description="AURA-X5 voice interaction service")
    parser.add_argument("--once", action="store_true", help="Run a single listen->reply turn and exit")
    parser.add_argument("--say", default=None, help="Speak this text through the speaker and exit")
    parser.add_argument("--ask", default=None, help="Send a text prompt through Agent -> streaming TTS and exit")
    parser.add_argument("--volume", type=int, default=VOLUME_DEFAULT)
    parser.add_argument("--no-barge-in", action="store_true")
    parser.add_argument("--profile", default="deepseek_chan")
    args = parser.parse_args()

    cfg = VoiceConfig(volume=args.volume, barge_in=not args.no_barge_in, voice_profile=args.profile)
    svc = VoiceService(cfg)
    report = svc.init_backends()
    print("[voice] backends:", report, flush=True)

    if args.say:
        svc.speak_text(args.say, emotion=emotion_from_text(args.say), source="cli")
        svc._agent.close()
        return 0

    if args.ask:
        svc._handle_utterance_text(args.ask, source="cli")
        svc._agent.close()
        return 0

    if args.once:
        wav = svc._listen_once()
        if wav is None:
            print("[voice] no speech captured", flush=True)
            svc._agent.close()
            return 1
        text = svc._understand(wav)
        print("[voice] transcript:", text, flush=True)
        if text is None:
            svc._agent.close()
            return 1
        svc._handle_utterance_text(text, source="voice")
        svc._agent.close()
        return 0

    svc.start()
    print(f"[voice] service running on 127.0.0.1:{cfg.control_port} (Ctrl+C to stop)", flush=True)
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        svc.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

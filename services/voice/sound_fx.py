"""Synthesised audio cues and emotion sound effects played through the LM386 speaker.

Generates clean, warm 16kHz PCM chimes cached on disk so there are zero missing asset files
and playback latency stays under ~20ms.
"""
from __future__ import annotations

import math
import struct
import subprocess
import threading
import wave
from pathlib import Path
from typing import Sequence, Tuple

from audio_io import PLAYBACK_DEVICE

SAMPLE_RATE = 16000
CACHE_DIR = Path("/tmp/aura_sfx")

# Each cue is a sequence of (frequency_hz, duration_s, amplitude) notes.
CUE_PATTERNS: dict[str, Sequence[Tuple[float, float, float]]] = {
    "wake": ((587.33, 0.08, 0.30), (880.0, 0.13, 0.34)),
    "listen": ((659.25, 0.07, 0.25), (783.99, 0.09, 0.28)),
    "think": ((523.25, 0.06, 0.18), (659.25, 0.07, 0.18)),
    "happy": ((523.25, 0.07, 0.28), (659.25, 0.07, 0.30), (783.99, 0.12, 0.34)),
    "surprised": ((440.0, 0.06, 0.26), (987.77, 0.14, 0.34)),
    "gesture": ((740.0, 0.055, 0.24),),
    "stop": ((523.25, 0.06, 0.22), (392.0, 0.10, 0.20)),
    "sleep": ((587.33, 0.09, 0.20), (440.0, 0.14, 0.18)),
    "notify": ((659.25, 0.08, 0.26), (880.0, 0.08, 0.26), (1046.5, 0.13, 0.30)),
}


def _render_cue(notes: Sequence[Tuple[float, float, float]]) -> bytes:
    pcm = bytearray()
    for freq, dur, amp in notes:
        n = max(1, int(SAMPLE_RATE * dur))
        attack = max(1, int(SAMPLE_RATE * 0.012))
        release = max(1, int(SAMPLE_RATE * 0.025))
        for i in range(n):
            env = 1.0
            if i < attack:
                env = i / float(attack)
            elif i > n - release:
                env = max(0.0, (n - i) / float(release))
            t = i / float(SAMPLE_RATE)
            # Soft fundamental + gentle 2nd harmonic for a warm desktop-companion chime.
            sample = (math.sin(2.0 * math.pi * freq * t) + 0.18 * math.sin(4.0 * math.pi * freq * t)) * 0.85
            val = max(-0.95, min(0.95, sample * amp * env))
            pcm.extend(struct.pack("<h", int(val * 32767.0)))
    return bytes(pcm)


def ensure_cue_wav(name: str, cache_dir: Path = CACHE_DIR) -> Path:
    pattern = CUE_PATTERNS.get(name)
    if pattern is None:
        raise ValueError(f"unknown sound cue: {name!r}")
    cache_dir.mkdir(parents=True, exist_ok=True)
    wav_path = cache_dir / f"{name}.wav"
    if not wav_path.exists() or wav_path.stat().st_size <= 44:
        pcm = _render_cue(pattern)
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(pcm)
    return wav_path


class SoundFX:
    """Thread-safe cue player pinned to the ES8326 -> LM386 playback device."""

    def __init__(self, device: str = PLAYBACK_DEVICE, enabled: bool = True, speaker_gate=None):
        self.device = device
        self.enabled = enabled
        self._speaker_gate = speaker_gate
        self._lock = threading.Lock()

    def play(self, name: str, blocking: bool = False) -> bool:
        if not self.enabled or name not in CUE_PATTERNS:
            return False
        wav = ensure_cue_wav(name)

        def _do() -> None:
            with self._lock:
                if self._speaker_gate is not None:
                    self._speaker_gate.acquire()
                try:
                    subprocess.run(
                        ["aplay", "-q", "-D", self.device, str(wav)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                        check=False,
                    )
                finally:
                    if self._speaker_gate is not None:
                        self._speaker_gate.release()

        if blocking:
            _do()
        else:
            threading.Thread(target=_do, name=f"sfx-{name}", daemon=True).start()
        return True

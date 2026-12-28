"""INMP441 capture, explicit left-channel decoding, adaptive VAD, and fixed barge-in detection.

Hardware facts verified on this RDK X5:
  * capture device = hw:CARD=duplexaudioi2s1,DEV=0 (S32_LE, 2 channels, 48kHz)
  * INMP441 has L/R tied to GND -> channel 0 carries real microphone audio, channel 1 is silent
  * explicit left-channel extraction + 3x boxcar decimation (48kHz -> 16kHz) avoids relying on
    external modules and uses NumPy when available to keep CPU load low (~2%)
  * EchoAwareBargeIn computes its threshold from the *previous* quiet/echo baseline window
    BEFORE evaluating the current frame, and freezes baseline updates while speech energy is
    above threshold so human barge-in can actually trigger.
"""
from __future__ import annotations

import math
import struct
import subprocess
import threading
import time
import wave
from dataclasses import dataclass
from typing import Any, Callable, List, Optional

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore

CAPTURE_DEVICE = "hw:CARD=duplexaudioi2s1,DEV=0"
HW_FORMAT = "S32_LE"
HW_CHANNELS = 2
HW_RATE = 48000
TARGET_RATE = 16000
ACTIVE_CHANNEL = 0  # Left channel (INMP441 L/R -> GND)

TARGET_FLOOR = 0.022
GAIN_MIN = 2.0
GAIN_MAX = 24.0


class DCBlocker:
    """2nd-order Butterworth high-pass filter (~160Hz @ 16kHz) removing DC bias, 50Hz/100Hz PWM hum, and desk rumble."""

    def __init__(self, r: float = 0.96, cutoff_hz: float = 160.0, sample_rate: int = TARGET_RATE):
        self.r = r
        self.cutoff_hz = max(40.0, min(400.0, float(cutoff_hz)))
        self.sample_rate = max(8000, int(sample_rate))
        w0 = 2.0 * math.pi * self.cutoff_hz / float(self.sample_rate)
        cos_w0 = math.cos(w0)
        sin_w0 = math.sin(w0)
        alpha = sin_w0 / math.sqrt(2.0)  # Q = 0.7071 (Butterworth)
        a0 = 1.0 + alpha
        self.b0 = ((1.0 + cos_w0) * 0.5) / a0
        self.b1 = -(1.0 + cos_w0) / a0
        self.b2 = self.b0
        self.a1 = (-2.0 * cos_w0) / a0
        self.a2 = (1.0 - alpha) / a0
        # Direct Form II Transposed state
        self.z1 = 0.0
        self.z2 = 0.0

    def process(self, samples: List[float]) -> tuple[List[float], float]:
        n = len(samples)
        if n == 0:
            return [], 0.0
        out = [0.0] * n
        sq_sum = 0.0
        b0, b1, b2, a1, a2 = self.b0, self.b1, self.b2, self.a1, self.a2
        z1, z2 = self.z1, self.z2
        for i, x in enumerate(samples):
            y = b0 * x + z1
            z1 = b1 * x - a1 * y + z2
            z2 = b2 * x - a2 * y
            out[i] = y
            sq_sum += y * y
        self.z1, self.z2 = z1, z2
        rms = math.sqrt(sq_sum / float(n))
        return out, rms


def decode_left_channel_16k(
    chunk: bytes,
    fmt: str = HW_FORMAT,
    channels: int = HW_CHANNELS,
    hw_rate: int = HW_RATE,
    active_channel: int = ACTIVE_CHANNEL,
) -> List[float]:
    """Extract the active INMP441 channel (ch0=left) and decimate to 16kHz float samples."""
    decim = max(1, hw_rate // TARGET_RATE)
    if np is not None:
        if fmt == "S32_LE":
            usable = (len(chunk) // (4 * channels)) * (4 * channels)
            if usable == 0:
                return []
            arr = np.frombuffer(chunk[:usable], dtype="<i4").reshape(-1, channels)
            # INMP441 24-bit PCM is left-aligned in the 32-bit I2S frame (bits 31..8).
            # Shift right by 8 bits to strip low-byte padding/noise, then divide by 2^23 (8388608.0)
            # to normalize signed 24-bit samples to [-1.0, 1.0).
            mono = (arr[:, active_channel] >> 8).astype(np.float32) * (1.0 / 8388608.0)
        else:
            usable = (len(chunk) // (2 * channels)) * (2 * channels)
            if usable == 0:
                return []
            arr = np.frombuffer(chunk[:usable], dtype="<i2").reshape(-1, channels)
            mono = arr[:, active_channel].astype(np.float32) * (1.0 / 32768.0)
        if decim > 1:
            n_out = len(mono) // decim
            if n_out == 0:
                return []
            mono = mono[: n_out * decim].reshape(n_out, decim).mean(axis=1)
        return mono.tolist()

    # Pure-Python fallback
    if fmt == "S32_LE":
        cnt = len(chunk) // 4
        vals = struct.unpack(f"<{cnt}i", chunk[: cnt * 4])
        inv = 1.0 / 8388608.0
        # Same signed 24-bit normalization (>> 8 / 2^23) as the numpy branch.
        mono_list = [(vals[i] >> 8) * inv for i in range(active_channel, cnt, channels)]
    else:
        cnt = len(chunk) // 2
        vals = struct.unpack(f"<{cnt}h", chunk[: cnt * 2])
        inv = 1.0 / 32768.0
        mono_list = [vals[i] * inv for i in range(active_channel, cnt, channels)]

    if decim == 1:
        return mono_list
    n_out = len(mono_list) // decim
    inv_d = 1.0 / float(decim)
    return [sum(mono_list[i * decim : (i + 1) * decim]) * inv_d for i in range(n_out)]


@dataclass
class FloorMeasurement:
    raw_median: float
    raw_p90: float
    raw_max: float
    chunks: int

    @property
    def raw_rms(self) -> float:
        return self.raw_median


def measure_floor(seconds: float = 1.2, device: str = CAPTURE_DEVICE) -> FloorMeasurement:
    """Record a short window and return the raw (un-gained) left-channel RMS distribution."""
    for attempt in range(2):  # one retry on transient all-zero windows (I2S glitches)
        levels: list[float] = _measure_floor_once(seconds, device)
        if levels:
            break
    if not levels:
        raise RuntimeError("capture produced no audio while measuring the noise floor")
    levels.sort()
    n = len(levels)
    return FloorMeasurement(
        raw_median=levels[n // 2],
        raw_p90=levels[int(n * 0.9)],
        raw_max=levels[-1],
        chunks=n,
    )


def _measure_floor_once(seconds: float, device: str) -> list[float]:
    """Single capture pass used by measure_floor; returns per-chunk RMS levels."""
    cmd = ["arecord", "-q", "-t", "raw", "-f", HW_FORMAT, "-r", str(HW_RATE), "-c", str(HW_CHANNELS), "-D", device]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    chunk_bytes = ((HW_RATE * 50) // 1000) * HW_CHANNELS * 4
    dc = DCBlocker()
    levels: list[float] = []
    t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < seconds:
            assert proc.stdout is not None
            raw = proc.stdout.read(chunk_bytes)
            if len(raw) < chunk_bytes:
                break
            _, lvl = dc.process(decode_left_channel_16k(raw))
            levels.append(lvl)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
    return levels


def calibrate_gain(
    measurement: FloorMeasurement | None = None,
    device: str = CAPTURE_DEVICE,
) -> tuple[float, FloorMeasurement]:
    """Pick a capture gain that keeps ambient noise well under the VAD start threshold."""
    m = measurement or measure_floor(device=device)
    if m.raw_median <= 1e-7:
        return GAIN_MAX, m
    gain = TARGET_FLOOR / m.raw_median
    return max(GAIN_MIN, min(GAIN_MAX, gain)), m


@dataclass
class VadConfig:
    """All thresholds are relative to the live ambient noise floor."""

    onset_ratio: float = 2.6
    sustain_ratio: float = 1.55
    onset_chunks: int = 3
    min_speech_s: float = 0.25
    silence_stop_s: float = 0.75
    max_record_s: float = 12.0
    idle_timeout_s: float = 15.0
    calib_s: float = 0.5
    pre_roll_chunks: int = 8
    abs_min_raw: float = 0.0045
    max_floor_cap: float = 0.08  # protects against temporary fan spin-up making VAD deaf


class StreamingVAD:
    """Capture one utterance from INMP441 left channel with a self-calibrating energy VAD."""

    def __init__(self, gain: float = 4.0, device: str = CAPTURE_DEVICE, config: VadConfig | None = None):
        self.gain = gain
        self.device = device
        self.cfg = config or VadConfig()
        self.last_floor = 0.0
        self.last_onset = 0.0
        self.last_peak = 0.0
        self.last_peak_ratio = 0.0
        self.last_exit = ""

    def _open(self) -> subprocess.Popen:
        cmd = [
            "arecord", "-q", "-t", "raw",
            "-f", HW_FORMAT, "-r", str(HW_RATE), "-c", str(HW_CHANNELS),
            "-D", self.device,
        ]
        return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def record(
        self,
        out_wav: Any,
        on_speech_start: Optional[Callable[[], None]] = None,
        on_level: Optional[Callable[[float, bool], None]] = None,
        should_abort: Optional[Callable[[], bool]] = None,
        idle_timeout_s: Optional[float] = None,
        is_suppressed: Optional[Callable[[], bool]] = None,
    ) -> bool:
        chunk_ms = 50
        chunk_bytes = ((HW_RATE * chunk_ms) // 1000) * HW_CHANNELS * 4
        cfg = self.cfg
        timeout_s = idle_timeout_s if idle_timeout_s is not None else cfg.idle_timeout_s

        proc = self._open()
        dc = DCBlocker()
        captured: list[float] = []
        pre_roll: list[list[float]] = []
        calib_levels: list[float] = []
        speaking = False
        onset_streak = 0
        silent_chunks = 0
        speech_chunks = 0
        idx = 0
        self.last_exit = ""

        calib_chunks = max(4, int((cfg.calib_s * 1000) / chunk_ms))
        max_silent = max(1, int((cfg.silence_stop_s * 1000) / chunk_ms))
        min_chunks = max(2, int((cfg.min_speech_s * 1000) / chunk_ms))
        t_start = time.monotonic()
        t_speech = t_start

        try:
            for i in range(calib_chunks):
                if should_abort and should_abort():
                    self.last_exit = "aborted_during_calibration"
                    return False
                assert proc.stdout is not None
                raw = proc.stdout.read(chunk_bytes)
                if len(raw) < chunk_bytes:
                    self.last_exit = f"stream_ended_during_calibration({len(raw)}/{chunk_bytes})"
                    return False
                floats, raw_lvl = dc.process(decode_left_channel_16k(raw))
                calib_levels.append(raw_lvl)
                if i >= 2:
                    pre_roll.append(floats)

            calib_levels.sort()
            # 25th percentile resists bursty desk/fan noise.
            floor = min(cfg.max_floor_cap, max(calib_levels[len(calib_levels) // 4], cfg.abs_min_raw / max(1.0, self.gain)))
            self.last_floor = floor
            onset_thresh = max(floor * cfg.onset_ratio, cfg.abs_min_raw)
            stop_thresh = max(floor * cfg.sustain_ratio, cfg.abs_min_raw * 0.65)
            self.last_onset = onset_thresh

            while True:
                if should_abort and should_abort():
                    self.last_exit = "aborted_while_waiting"
                    return False
                assert proc.stdout is not None
                raw = proc.stdout.read(chunk_bytes)
                if len(raw) < chunk_bytes:
                    self.last_exit = f"stream_ended({len(raw)}/{chunk_bytes}) after {idx} chunks"
                    break
                floats, raw_lvl = dc.process(decode_left_channel_16k(raw))
                now = time.monotonic()
                idx += 1

                if on_level and (idx % 3 == 0):
                    try:
                        norm = min(1.0, max(0.0, (raw_lvl - floor) / max(onset_thresh * 1.5, 1e-4)))
                        on_level(norm, speaking)
                    except Exception:
                        pass

                if not speaking:
                    suppressed = bool(is_suppressed and is_suppressed())
                    if suppressed:
                        # Servo is actively moving: freeze floor estimation & suppress false VAD triggers.
                        onset_streak = 0
                        pre_roll.clear()
                        if now - t_start >= timeout_s:
                            self.last_exit = "idle_timeout"
                            return False
                        continue
                    # Only track slow floor changes when audio is quiet.
                    if raw_lvl < floor * 1.8:
                        floor = min(cfg.max_floor_cap, floor * 0.92 + raw_lvl * 0.08)
                        self.last_floor = floor
                        onset_thresh = max(floor * cfg.onset_ratio, cfg.abs_min_raw)
                        stop_thresh = max(floor * cfg.sustain_ratio, cfg.abs_min_raw * 0.65)
                        self.last_onset = onset_thresh
                    pre_roll.append(floats)
                    if len(pre_roll) > cfg.pre_roll_chunks:
                        pre_roll.pop(0)
                    if raw_lvl >= onset_thresh:
                        onset_streak += 1
                        if onset_streak >= cfg.onset_chunks:
                            speaking = True
                            t_speech = now
                            for blk in pre_roll:
                                captured.extend(blk)
                            speech_chunks = onset_streak
                            if on_speech_start:
                                on_speech_start()
                    else:
                        onset_streak = 0
                        if now - t_start >= timeout_s:
                            self.last_exit = "idle_timeout"
                            return False
                else:
                    captured.extend(floats)
                    speech_chunks += 1
                    if raw_lvl < stop_thresh:
                        silent_chunks += 1
                        if silent_chunks >= max_silent:
                            self.last_exit = "speech_end_silence"
                            break
                    else:
                        silent_chunks = 0
                    if now - t_speech >= cfg.max_record_s:
                        self.last_exit = "max_record_reached"
                        break
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()

        if not captured or speech_chunks < min_chunks:
            self.last_exit = self.last_exit or f"too_short(speech_chunks={speech_chunks})"
            return False
        if len(captured) < int(TARGET_RATE * cfg.min_speech_s):
            self.last_exit = "too_short_samples"
            return False

        peak = max(abs(x) for x in captured)
        if peak < cfg.abs_min_raw * 1.5:
            self.last_exit = "peak_too_low"
            return False
        self.last_peak = peak
        self.last_peak_ratio = peak / max(floor, 1e-9)
        eff_gain = min(42.0, max(1.0, 0.82 / max(peak, 1e-6)))
        pcm = bytearray(len(captured) * 2)
        for i, x in enumerate(captured):
            v = max(-0.98, min(0.98, x * eff_gain))
            struct.pack_into("<h", pcm, i * 2, int(v * 32767.0))

        with wave.open(str(out_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(TARGET_RATE)
            wf.writeframes(pcm)
        return True


def evaluate_barge_in_step(
    lvl: float,
    baseline_window: list[float],
    *,
    min_thresh: float,
    margin: float,
    window_chunks: int,
    warmup_done: bool,
    hot: int,
    sustain_chunks: int,
) -> tuple[bool, float, int]:
    """Pure step function for EchoAwareBargeIn (unit-testable, no self-masking bug).

    Computes the threshold from the *existing* baseline before considering `lvl`,
    and only folds `lvl` into the baseline when it is below threshold.
    """
    if not warmup_done or not baseline_window:
        baseline_window.append(lvl)
        if len(baseline_window) > window_chunks:
            baseline_window.pop(0)
        return False, min_thresh, 0

    ordered = sorted(baseline_window)
    # 85th percentile tracks ambient + any steady speaker bleed without letting spikes dominate.
    ref = ordered[min(len(ordered) - 1, int(len(ordered) * 0.85))]
    thresh = max(min_thresh, ref * margin)

    if lvl >= thresh:
        hot += 1
        triggered = hot >= sustain_chunks
        return triggered, thresh, hot

    # Quiet/normal frame: decay hot counter and adapt baseline slowly.
    hot = max(0, hot - 1)
    baseline_window.append(lvl)
    if len(baseline_window) > window_chunks:
        baseline_window.pop(0)
    return False, thresh, hot


class EchoAwareBargeIn:
    """Detect the user speaking over TTS playback without false speaker-echo triggers."""

    def __init__(
        self,
        interrupt_event: Any,
        gain: float = 3.0,
        min_thresh: float = 0.08,
        margin: float = 2.2,
        sustain_chunks: int = 4,
        window_chunks: int = 24,
        warmup_chunks: int = 5,
        device: str = CAPTURE_DEVICE,
        is_suppressed: Optional[Callable[[], bool]] = None,
    ):
        self.interrupt_event = interrupt_event
        self.gain = gain
        self.min_thresh = min_thresh
        self.margin = margin
        self.sustain_chunks = sustain_chunks
        self.window_chunks = window_chunks
        self.warmup_chunks = warmup_chunks
        self.device = device
        self.is_suppressed = is_suppressed
        self._stop = False
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None
        self.last_level = 0.0
        self.last_threshold = 0.0

    def start(self) -> None:
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="barge-in", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                proc.kill()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None

    def _run(self) -> None:
        cmd = ["arecord", "-q", "-t", "raw", "-f", HW_FORMAT, "-r", str(HW_RATE), "-c", str(HW_CHANNELS), "-D", self.device]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except Exception:
            return
        self._proc = proc
        chunk_bytes = ((HW_RATE * 50) // 1000) * HW_CHANNELS * 4
        dc = DCBlocker()
        baseline: list[float] = []
        hot = 0
        idx = 0
        try:
            while not self._stop and not self.interrupt_event.is_set():
                assert proc.stdout is not None
                raw = proc.stdout.read(chunk_bytes)
                if len(raw) < chunk_bytes:
                    break
                _, raw_lvl = dc.process(decode_left_channel_16k(raw))
                lvl = raw_lvl * self.gain
                idx += 1
                self.last_level = lvl
                if self.is_suppressed and self.is_suppressed():
                    hot = 0
                    continue
                triggered, thresh, hot = evaluate_barge_in_step(
                    lvl,
                    baseline,
                    min_thresh=self.min_thresh,
                    margin=self.margin,
                    window_chunks=self.window_chunks,
                    warmup_done=idx > self.warmup_chunks,
                    hot=hot,
                    sustain_chunks=self.sustain_chunks,
                )
                self.last_threshold = thresh
                if triggered:
                    self.interrupt_event.set()
                    break
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            self._proc = None

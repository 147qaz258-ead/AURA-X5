"""ALSA plumbing for the INMP441 (I2S1 capture) and the 3.5mm -> LM386 speaker path.

Hardware facts verified on this RDK X5:
  * capture  = card `duplexaudioi2s1` (dw_i2s1 + google,voicehat), locked to S32_LE / 2ch / 48kHz
  * INMP441 has L/R tied to GND, so only channel 0 carries audio
  * playback = card `duplexaudio` (ES8326 codec driving the 3.5mm jack)
  * mixer    = card 1, controls DAC / HPL / HPR all range 0..191 (191 == 0 dB)

`whale01.platform_adapter.detect_playback_device()` prefers the I2S1 card, which is NOT where the
LM386 is wired, so this module pins playback to the ES8326 card explicitly.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import Dict, Optional

CAPTURE_DEVICE = "hw:CARD=duplexaudioi2s1,DEV=0"
PLAYBACK_DEVICE = "plughw:CARD=duplexaudio,DEV=0"
PLAYBACK_CARD = 1

# ES8326 "HPVol SPKVol" enum: 0 = HPL+HPL, 1 = HPL+HPR
ROUTE_HPL_HPL = 0
ROUTE_HPL_HPR = 1


@dataclass
class MixerControl:
    name: str
    min: int
    max: int
    value: int

    @property
    def percent(self) -> int:
        span = self.max - self.min
        return int(round(100 * (self.value - self.min) / span)) if span else 0


class AlsaMixer:
    """Thin wrapper over `amixer` that always reads the real range before writing."""

    def __init__(self, card: int = PLAYBACK_CARD):
        self.card = card

    def _run(self, *args: str) -> str:
        proc = subprocess.run(
            ["amixer", "-c", str(self.card), *args],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return (proc.stdout or "") + (proc.stderr or "")

    def read(self, control: str) -> Optional[MixerControl]:
        out = self._run("get", control)
        limits = re.search(r"Limits:\s+\w+\s+(-?\d+)\s+-\s+(-?\d+)", out)
        if not limits:
            return None
        lo, hi = int(limits.group(1)), int(limits.group(2))
        mono = re.search(r"Mono:\s+\w+\s+(-?\d+)", out)
        if mono:
            val = int(mono.group(1))
        else:
            front = re.search(r"Front Left:\s+\w+\s+(-?\d+)", out)
            if not front:
                return None
            val = int(front.group(1))
        return MixerControl(control, lo, hi, val)

    def set_volume(self, control: str, value: int) -> MixerControl:
        cur = self.read(control)
        if cur is None:
            raise RuntimeError(f"ALSA control {control!r} not found on card {self.card}")
        clamped = max(cur.min, min(cur.max, int(value)))
        self._run("cset", f"numid={self.numid(control)}", str(clamped))
        after = self.read(control)
        if after is None or after.value != clamped:
            raise RuntimeError(f"failed to set {control}={clamped} (read back {after.value if after else '?'})")
        return after

    def numid(self, control: str) -> int:
        """Resolve a control name to its numeric id (`cset name=` is unreliable here).

        `amixer get` accepts short names like `DAC` / `HPVol SPKVol`, while `amixer controls`
        lists the full names (`DAC Playback Volume` / `HPVol SPKVol Switch`), so fall back to
        a suffix match instead of hard-coding ids.
        """
        out = self._run("controls")
        exact = re.search(rf"numid=(\d+),iface=MIXER,name='{re.escape(control)}'", out)
        if exact:
            return int(exact.group(1))
        fuzzy = re.search(rf"numid=(\d+),iface=MIXER,name='{re.escape(control)} [A-Za-z ]+'", out)
        if fuzzy:
            return int(fuzzy.group(1))
        raise RuntimeError(f"ALSA control {control!r} has no numid on card {self.card}")

    def set_enum(self, control: str, index: int) -> None:
        out = self._run("cset", f"numid={self.numid(control)}", str(index))
        if not re.search(rf"values={index}\b", out):
            raise RuntimeError(f"failed to set enum {control}={index}: {out.strip()[:200]}")

    def set_raw_control(self, full_name: str, value: int) -> None:
        out = self._run("controls")
        exact = re.search(rf"numid=(\d+),iface=MIXER,name='{re.escape(full_name)}'", out)
        if not exact:
            return
        self._run("cset", f"numid={exact.group(1)}", str(int(value)))

    def snapshot(self, controls: tuple[str, ...] = ("DAC", "HPL", "HPR")) -> Dict[str, Dict[str, int]]:
        snap: Dict[str, Dict[str, int]] = {}
        for name in controls:
            ctl = self.read(name)
            if ctl:
                snap[name] = {"value": ctl.value, "min": ctl.min, "max": ctl.max, "percent": ctl.percent}
        return snap


VOLUME_MIN = 135   # -28.0 dB (quiet audible floor on LM386)
VOLUME_MAX = 191   #   0.0 dB (full scale)
VOLUME_DEFAULT = 174  # -8.5 dB (clean headroom into LM386 without buzz/clipping)


def set_speaker_volume(mixer: AlsaMixer, value: int) -> Dict[str, object]:
    """Adjust speaker level on HPL/HPR while keeping DAC aligned cleanly."""
    clamped = max(VOLUME_MIN, min(VOLUME_MAX, int(value)))
    mixer.set_raw_control("DAC Playback Volume", clamped)
    for control in ("HPL", "HPR"):
        mixer.set_volume(control, clamped)
    return {"value": clamped, "snapshot": mixer.snapshot()}


def ensure_speaker_route(mixer: AlsaMixer | None = None, volume: int = VOLUME_DEFAULT) -> Dict[str, object]:
    """Configure ES8326 3.5mm -> LM386 output with low-noise gain staging.

    Mutes unused ES8326 ADC/SPK/crosstalk stages and keeps analog HP stage at 2/5
    so the external LM386 amplifier does not amplify idle codec hiss or clip into buzz.
    """
    mixer = mixer or AlsaMixer()
    mixer.set_enum("HPVol SPKVol", ROUTE_HPL_HPR)
    # Mute unused ES8326 capture & speaker paths that leak analog noise
    for ctl in ("ADC PGA Gain Volume", "CROSSTALK1", "CROSSTALK2", "SPKL Playback Volume", "SPKR Playback Volume"):
        mixer.set_raw_control(ctl, 0)
    mixer.set_raw_control("DAC Ramp Rate", 4)
    mixer.set_raw_control("HPL Volume", 2)
    mixer.set_raw_control("HPR Volume", 2)
    res = set_speaker_volume(mixer, volume)
    return {"route": "HPL+HPR", "volume": res["value"], "snapshot": res["snapshot"]}


def persist_alsa_state() -> bool:
    """Store mixer state so the settings survive reboot."""
    proc = subprocess.run(["alsactl", "store"], capture_output=True, text=True, timeout=20)
    return proc.returncode == 0

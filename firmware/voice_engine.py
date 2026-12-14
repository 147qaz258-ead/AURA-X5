"""AURA-X5 RDK X5 Edge Offline Voice Engine: SenseVoice Emotion ASR + sherpa-onnx Chinese TTS (Phase 3).

Provides:
  - `parse_sensevoice_output`: Extracts clean Chinese/English transcript, language tag,
    emotion label (happy/sad/angry/anxious/neutral), and matching pet mood from SenseVoice tokens.
  - `SenseVoiceEngine` & `SherpaTTSEngine`: Real offline RDK X5 wrappers using sherpa-onnx / aplay;
    fail fast with `VoiceEngineUnavailableError` when models or runtime are missing.
"""
from dataclasses import dataclass, asdict
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Any, Dict, Optional


class VoiceEngineUnavailableError(RuntimeError):
    """Raised when offline SenseVoice / sherpa-onnx runtime or models are unavailable."""


EMOTION_TO_PET_MOOD: Dict[str, str] = {
    "happy": "happy",
    "sad": "sleep",
    "angry": "surprised",
    "anxious": "thinking",
    "neutral": "idle",
}

TAG_RE = re.compile(r"<\|([^|]+)\|>")


@dataclass
class VoiceTranscript:
    raw_text: str
    clean_text: str
    language: str
    emotion: str
    pet_mood: str
    event_tag: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def parse_sensevoice_output(raw_text: str) -> VoiceTranscript:
    """Parse SenseVoice structured tokens such as `<|zh|><|HAPPY|><|Speech|>你好呀`."""
    tags = TAG_RE.findall(raw_text or "")
    clean = TAG_RE.sub("", raw_text or "").strip()

    lang = "zh"
    emotion = "neutral"
    event_tag = ""

    for tag in tags:
        low = tag.strip().lower()
        if low in ("zh", "en", "ja", "ko", "yue"):
            lang = low
        elif low in ("happy", "excited"):
            emotion = "happy"
        elif low in ("sad", "cry"):
            emotion = "sad"
        elif low in ("angry", "fearful"):
            emotion = "angry"
        elif low in ("neutral",):
            emotion = "neutral"
        elif low in ("sigh", "cough", "laughter", "applause"):
            event_tag = low
            if low == "sigh" and emotion == "neutral":
                emotion = "anxious"

    pet_mood = EMOTION_TO_PET_MOOD.get(emotion, "idle")
    return VoiceTranscript(
        raw_text=raw_text or "",
        clean_text=clean,
        language=lang,
        emotion=emotion,
        pet_mood=pet_mood,
        event_tag=event_tag,
    )


class SenseVoiceEngine:
    """Offline SenseVoice ASR wrapper powered by sherpa-onnx on RDK X5 ARM64."""

    def __init__(self, model_dir: Path, num_threads: int = 4):
        self.model_dir = Path(model_dir)
        model_file = self.model_dir / "model.int8.onnx"
        tokens_file = self.model_dir / "tokens.txt"
        if not model_file.exists() or not tokens_file.exists():
            raise VoiceEngineUnavailableError(
                f"SenseVoice model files missing in {self.model_dir} (expected model.int8.onnx & tokens.txt)"
            )
        try:
            import sherpa_onnx  # type: ignore

            self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(model_file),
                tokens=str(tokens_file),
                num_threads=num_threads,
                use_itn=True,
                debug=False,
            )
        except Exception as exc:
            raise VoiceEngineUnavailableError(f"sherpa-onnx SenseVoice init failed: {exc}") from exc

    def transcribe_pcm_f32(self, samples_f32, sample_rate: int = 16000) -> VoiceTranscript:
        stream = self.recognizer.create_stream()
        stream.accept_waveform(sample_rate, samples_f32)
        self.recognizer.decode_stream(stream)
        return parse_sensevoice_output(stream.result.text)


class SherpaTTSEngine:
    """Offline Chinese TTS wrapper (Matcha-TTS / VITS via sherpa-onnx + aplay)."""

    def __init__(self, model_path: Path, tokens_path: Path, lexicon_path: Optional[Path] = None, num_threads: int = 2):
        self.model_path = Path(model_path)
        self.tokens_path = Path(tokens_path)
        if not self.model_path.exists() or not self.tokens_path.exists():
            raise VoiceEngineUnavailableError(f"TTS model/tokens missing: {self.model_path}")
        try:
            import sherpa_onnx  # type: ignore

            vits_cfg = sherpa_onnx.OfflineTtsVitsModelConfig(
                model=str(self.model_path),
                tokens=str(self.tokens_path),
                lexicon=str(lexicon_path) if lexicon_path and Path(lexicon_path).exists() else "",
            )
            tts_cfg = sherpa_onnx.OfflineTtsConfig(
                model=sherpa_onnx.OfflineTtsModelConfig(vits=vits_cfg, num_threads=num_threads),
            )
            self.tts = sherpa_onnx.OfflineTts(tts_cfg)
        except Exception as exc:
            raise VoiceEngineUnavailableError(f"sherpa-onnx TTS init failed: {exc}") from exc

    def speak(self, text: str, play_audio: bool = True) -> Path:
        import wave
        import numpy as np

        audio = self.tts.generate(text, sid=0, speed=1.0)
        pcm16 = np.clip(np.asarray(audio.samples, dtype=np.float32) * 32767.0, -32768, 32767).astype(np.int16)
        wav_path = Path(tempfile.gettempdir()) / "aura_x5_tts.wav"
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(int(audio.sample_rate))
            wf.writeframes(pcm16.tobytes())
        if play_audio:
            subprocess.run(["aplay", "-q", str(wav_path)], check=False)
        return wav_path

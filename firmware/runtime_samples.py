"""Small, process-local measurements. Never retain images or raw OCR text."""
import threading
import time
from collections import deque

_lock = threading.Lock()
_samples = {}
_touches = 0


def record(name, ms, **fields):
    with _lock:
        history = _samples.setdefault(name, deque(maxlen=600))
        history.append(dict(ts=time.time(), ms=ms, **fields))


def snapshot():
    now = time.time()
    with _lock:
        out = {}
        for name, history in _samples.items():
            minute = [v for v in history if v["ts"] > now - 60]
            recent = [v for v in minute if v["ts"] > now - 5]
            out[name] = dict(history[-1], count=len(minute) if len(minute) < history.maxlen else None,
                             fps=len(recent) / 5 if recent else None,
                             avg_ms=sum(v["ms"] for v in recent) / len(recent) if recent else None)
        out["touch_count"] = _touches
        return out


def observe(event):
    global _touches
    topic = event.get("topic")
    if topic == "input.gesture" and str(event.get("kind")).startswith("touch_"):
        with _lock:
            _touches += 1
        record("touch", 0, electrode=str(event["kind"])[6:])
    elif topic == "voice.transcript" and not event.get("rejected"):
        seconds = event.get("asr_s")
        if isinstance(seconds, (int, float)):
            record("asr", round(seconds * 1000, 1))
    elif topic == "voice.tts" and isinstance(event.get("total_s"), (int, float)):
        record("tts", round(event["total_s"] * 1000, 1), emotion=event.get("emotion"))

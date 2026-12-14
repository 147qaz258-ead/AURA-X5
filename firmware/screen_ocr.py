"""Authenticated, in-memory screen OCR requests for the paired RDK X5."""

from __future__ import annotations

import io
import json
import secrets
import threading
import time
from typing import Any

REQUEST_AAD = b"aura-screen-ocr-request/1"
REPLY_AAD = b"aura-screen-ocr-reply/1"
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_REQUEST_BYTES = MAX_IMAGE_BYTES + 64
MAX_CLOCK_SKEW_MS = 120_000
MAX_IMAGE_PIXELS = 40_000_000
NONCE_TTL_SECONDS = 120
MAX_SEEN_NONCES = 4096


class ScreenOCRProcessor:
    """Decrypt one paired-PC frame, OCR it on RDK, and return a bound encrypted reply.

    Frames are never written to disk here. The PC owns encrypted evidence retention;
    this service only performs the on-device OCR operation.
    """

    def __init__(self) -> None:
        self._nonce_lock = threading.Lock()
        self._ocr_lock = threading.Lock()
        self._seen_nonces: dict[bytes, float] = {}

    def process(self, envelope: bytes, cipher: Any, reviewer: Any, now_ms: int | None = None) -> bytes:
        if not isinstance(envelope, bytes) or not 36 <= len(envelope) <= MAX_REQUEST_BYTES:
            raise ValueError("invalid request size")

        request_nonce = envelope[:12]
        try:
            plaintext = cipher.decrypt(request_nonce, envelope[12:], REQUEST_AAD)
        except Exception as error:
            raise ValueError("request authentication failed") from error

        if len(plaintext) <= 8:
            raise ValueError("missing frame")
        captured_at_ms = int.from_bytes(plaintext[:8], "big", signed=True)
        current_ms = int(time.time() * 1000) if now_ms is None else now_ms
        if abs(current_ms - captured_at_ms) > MAX_CLOCK_SKEW_MS:
            raise ValueError("expired request")

        image_bytes = plaintext[8:]
        if not image_bytes or len(image_bytes) > MAX_IMAGE_BYTES:
            raise ValueError("invalid image size")

        monotonic_now = time.monotonic()
        with self._nonce_lock:
            expired = [
                nonce for nonce, seen_at in self._seen_nonces.items()
                if monotonic_now - seen_at > NONCE_TTL_SECONDS
            ]
            for nonce in expired:
                self._seen_nonces.pop(nonce, None)
            if request_nonce in self._seen_nonces:
                raise ValueError("replayed request")
            self._seen_nonces[request_nonce] = monotonic_now
            while len(self._seen_nonces) > MAX_SEEN_NONCES:
                self._seen_nonces.pop(next(iter(self._seen_nonces)))

        if not getattr(reviewer, "ocr_ready", False):
            raise RuntimeError("RDK OCR is not ready")

        try:
            from PIL import Image
            import numpy as np

            with Image.open(io.BytesIO(image_bytes)) as source:
                if source.width <= 0 or source.height <= 0 or source.width * source.height > MAX_IMAGE_PIXELS:
                    raise ValueError("image dimensions exceed limit")
                rgb = source.convert("RGB")
                rgb.load()
                frame = np.asarray(rgb)
        except Exception as error:
            raise ValueError("invalid image") from error

        with self._ocr_lock:
            lines, _ = reviewer.extract_text_lines(frame)

        safe_lines = [
            line.strip()[:80]
            for line in lines
            if isinstance(line, str) and line.strip()
        ][:8]
        response_plaintext = request_nonce + json.dumps(
            safe_lines, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        response_nonce = secrets.token_bytes(12)
        return response_nonce + cipher.encrypt(response_nonce, response_plaintext, REPLY_AAD)

"""Cozmio Edge / AURA-X5 RDK X5 BPU Perception HTTP Service (CE-IMPL-020 §6.8-6.10).

Provides:
  - GET /health  : board, RDK OS, hbm_runtime status, model SHA-256, uptime
  - POST /v1/ocr : validates X-Frame-ID + X-Frame-SHA256 bytes integrity, runs 640-tiled BPU inference
  - GET /metrics : request totals, P50/P95 inference latency, last BPU execution timestamp

Strict No-Mock / Fail-Fast Policy:
  - SHA-256 mismatch returns HTTP 422 FRAME_HASH_MISMATCH.
  - Missing hbm_runtime / model returns HTTP 503 BPU_UNAVAILABLE (never falls back to CPU OCR).
"""
from collections import deque
import hashlib
import io
import os
from pathlib import Path
import platform
import time
from typing import Any, Deque, Dict, Optional
import numpy as np
from PIL import Image

from app.bpu_engine import BPUUnavailableError, RDKPerceptionEngine, plan_tiles


def read_rdk_os_version() -> str:
    ver_file = Path("/etc/version")
    if ver_file.exists():
        return ver_file.read_text(encoding="utf-8").strip()
    return "unknown"


class PerceptionServiceCore:
    """Framework-agnostic service core (testable with or without FastAPI installed)."""

    def __init__(self, model_path: Optional[Path] = None):
        self.started_at = time.time()
        self.last_inference_at: Optional[float] = None
        self.total_requests = 0
        self.success_count = 0
        self.failure_count = 0
        self.latencies_ms: Deque[float] = deque(maxlen=500)
        self.engine: Optional[RDKPerceptionEngine] = None
        self.bpu_error: Optional[str] = None

        try:
            self.engine = RDKPerceptionEngine(model_path=model_path)
        except BPUUnavailableError as exc:
            self.bpu_error = str(exc)

    def health(self) -> Dict[str, Any]:
        return {
            "board": "rdk-x5",
            "rdk_os_version": read_rdk_os_version(),
            "python_version": platform.python_version(),
            "hbm_runtime_version": self.engine.hbm_version if self.engine else None,
            "bpu_available": self.engine is not None,
            "model_loaded": self.engine is not None,
            "model_name": self.engine.model_name if self.engine else None,
            "model_sha256": self.engine.model_sha256 if self.engine else None,
            "error": self.bpu_error,
            "uptime_sec": round(time.time() - self.started_at, 2),
            "last_inference_at": self.last_inference_at,
        }

    def metrics(self) -> Dict[str, Any]:
        arr = np.asarray(self.latencies_ms, dtype=np.float64) if self.latencies_ms else None
        return {
            "total_requests": self.total_requests,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "avg_ms": round(float(arr.mean()), 2) if arr is not None else None,
            "p50_ms": round(float(np.percentile(arr, 50)), 2) if arr is not None else None,
            "p95_ms": round(float(np.percentile(arr, 95)), 2) if arr is not None else None,
            "last_inference_at": self.last_inference_at,
            "model_loaded": self.engine is not None,
        }


def handle_frame_request(
    core: PerceptionServiceCore,
    image_bytes: bytes,
    frame_id: str,
    expected_sha256: str,
) -> tuple[int, Dict[str, Any]]:
    core.total_requests += 1
    if not frame_id or not image_bytes:
        core.failure_count += 1
        return 400, {"error_code": "INVALID_FRAME", "message": "Missing frame_id or empty image body"}

    actual_sha = hashlib.sha256(image_bytes).hexdigest()
    if expected_sha256 and actual_sha.lower() != expected_sha256.strip().lower():
        core.failure_count += 1
        return 422, {
            "error_code": "FRAME_HASH_MISMATCH",
            "frame_id": frame_id,
            "expected_sha256": expected_sha256,
            "actual_sha256": actual_sha,
        }

    if core.engine is None:
        core.failure_count += 1
        return 503, {
            "error_code": "BPU_UNAVAILABLE",
            "frame_id": frame_id,
            "sha256": actual_sha,
            "message": core.bpu_error or "hbm_runtime not available on this host",
        }

    try:
        img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        arr = np.asarray(img, dtype=np.uint8)
        tiles = plan_tiles(arr.shape[1], arr.shape[0], tile_size=640, stride=512)
        total_ms = 0.0
        tile_results = []
        for box in tiles:
            crop = arr[box.y0:box.y1, box.x0:box.x1]
            res = core.engine.infer_rgb_tile(crop)
            total_ms += res["inference_ms"]
            tile_results.append({"box": [box.x0, box.y0, box.x1, box.y1], **res})

        core.success_count += 1
        core.last_inference_at = time.time()
        core.latencies_ms.append(round(total_ms, 2))
        return 200, {
            "frame_id": frame_id,
            "sha256": actual_sha,
            "target": "x5",
            "runtime": "hbm_runtime",
            "model": {"name": core.engine.model_name, "sha256": core.engine.model_sha256},
            "tile_count": len(tiles),
            "tiles": tile_results,
            "inference_ms": round(total_ms, 2),
            "status": "ok",
        }
    except Exception as exc:
        core.failure_count += 1
        return 500, {"error_code": "OCR_INFERENCE_FAILED", "frame_id": frame_id, "message": str(exc)}


def create_fastapi_app(core: Optional[PerceptionServiceCore] = None):
    from fastapi import FastAPI, Header, Request
    from fastapi.responses import JSONResponse

    svc = core or PerceptionServiceCore(
        model_path=Path(os.environ["RDK_BPU_MODEL"]) if os.environ.get("RDK_BPU_MODEL") else None
    )
    app = FastAPI(title="Cozmio Edge / AURA-X5 RDK Perception Service", version="2.0.0")

    @app.get("/health")
    async def health():
        return svc.health()

    @app.get("/metrics")
    async def metrics():
        return svc.metrics()

    @app.post("/v1/ocr")
    @app.post("/v1/perceive")
    async def perceive(
        request: Request,
        x_frame_id: str = Header(..., alias="X-Frame-ID"),
        x_frame_sha256: str = Header("", alias="X-Frame-SHA256"),
    ):
        body = await request.body()
        code, payload = handle_frame_request(svc, body, x_frame_id, x_frame_sha256)
        return JSONResponse(status_code=code, content=payload)

    return app


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(create_fastapi_app(), host="0.0.0.0", port=int(os.environ.get("RDK_PERCEPTION_PORT", "8090")))

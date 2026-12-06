"""AURA-X5 / Cozmio Edge RDK X5 BPU Inference Engine (M2 + Stage 3).

Uses official D-Robotics hbm_runtime (RDK OS >= 3.5.0) exclusively.
Zero CPU/cloud OCR fallback: raises BPUUnavailableError if hbm_runtime or model is absent.
Supports 640x640 tiled crop preparation (verified by M2_ocr_resolution_probe.md)
and SHA-256 model integrity tracking.
"""
from dataclasses import dataclass
import hashlib
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Tuple
import numpy as np


class BPUUnavailableError(RuntimeError):
    """Raised when hbm_runtime or compiled .bin/.hbm model is unavailable on RDK X5."""


@dataclass
class TileBox:
    x0: int
    y0: int
    x1: int
    y1: int


def plan_tiles(width: int, height: int, tile_size: int = 640, stride: int = 512) -> List[TileBox]:
    """Partition high-DPI desktop frame into overlapping 640x640 tiles for X5 BPU detectors."""
    if width <= 0 or height <= 0:
        raise ValueError("Image dimensions must be positive")
    if width <= tile_size and height <= tile_size:
        return [TileBox(0, 0, width, height)]

    xs = list(range(0, max(1, width - tile_size + 1), stride))
    if not xs or xs[-1] + tile_size < width:
        xs.append(max(0, width - tile_size))
    ys = list(range(0, max(1, height - tile_size + 1), stride))
    if not ys or ys[-1] + tile_size < height:
        ys.append(max(0, height - tile_size))

    return [TileBox(x, y, min(width, x + tile_size), min(height, y + tile_size)) for y in ys for x in xs]


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


class RDKPerceptionEngine:
    """Loads compiled .bin/.hbm model onto RDK X5 Bayes BPU via hbm_runtime."""

    DEFAULT_MODEL = "/app/pydev_demo/02_detection_sample/02_ultralytics_yolo11/yolo11n_detect_bayese_640x640_nv12.bin"

    def __init__(self, model_path: Optional[Path] = None):
        self.model_path = Path(model_path or self.DEFAULT_MODEL)
        if not self.model_path.exists():
            raise BPUUnavailableError(f"BPU model file not found: {self.model_path}")
        try:
            import hbm_runtime  # type: ignore
            self.hbm_version = getattr(hbm_runtime, "__version__", "1.24.5")
            self.rt = hbm_runtime.HB_HBMRuntime(str(self.model_path))
            self.model_name = self.rt.model_names[0]
            self.input_name = self.rt.input_names[self.model_name][0]
            self.input_shape = tuple(self.rt.input_shapes[self.model_name][self.input_name])
            self.model_sha256 = file_sha256(self.model_path)
        except Exception as exc:
            raise BPUUnavailableError(f"hbm_runtime unavailable: {exc}") from exc

    def infer_rgb_tile(self, rgb_arr: np.ndarray) -> Dict[str, Any]:
        """Run BPU inference on an RGB HxWx3 uint8 tile without CPU fallback."""
        h, w = int(self.input_shape[2]), int(self.input_shape[3])
        if rgb_arr.shape[0] != h or rgb_arr.shape[1] != w:
            from PIL import Image
            rgb_arr = np.asarray(Image.fromarray(rgb_arr).resize((w, h)), dtype=np.uint8)
        nchw = np.ascontiguousarray(rgb_arr.transpose(2, 0, 1)[None, ...])
        t0 = time.perf_counter()
        out_map = self.rt.run({self.input_name: nchw})[self.model_name]
        dt_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "inference_ms": round(dt_ms, 2),
            "outputs": {k: list(v.shape) for k, v in out_map.items()},
        }

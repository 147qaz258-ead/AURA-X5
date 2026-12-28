"""D-Robotics RDK X5 10 TOPS BPU Inference Service for AURA-X5.
Verified on RDK X5 Linux 6.1.83 (hbm_runtime 1.24.5 / HBRT 3.15.55.0).
Supports both NV12 (hbDNNDataType.NV12) and uint8 NCHW BPU models without CPU fallback.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List
import time
if __package__:
    from . import runtime_samples
else:
    import runtime_samples
import numpy as np
from PIL import Image


class BPUUnavailableError(RuntimeError):
    """Raised when hbm_runtime or compiled .bin/.hbm model is unavailable."""


@dataclass
class BPUInferenceResult:
    model_name: str
    latency_ms: float
    top_class_idx: int
    top_score: float
    outputs: List[Dict[str, Any]]
    bpu_core: str = "Bayes-10TOPS-INT8"


def rgb_to_nv12_tensor(rgb_hwc: np.ndarray, width: int, height: int) -> np.ndarray:
    """Convert an RGB HWC uint8 image to packed NV12 shape (1, H*3//2, W, 1)."""
    if rgb_hwc.shape[0] != height or rgb_hwc.shape[1] != width:
        pil = Image.fromarray(rgb_hwc.astype(np.uint8)).convert("RGB").resize((width, height))
        rgb = np.asarray(pil, dtype=np.float32)
    else:
        rgb = rgb_hwc.astype(np.float32)

    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    y = np.clip(0.299 * r + 0.587 * g + 0.114 * b, 0, 255).astype(np.uint8)
    u = np.clip(-0.168736 * r - 0.331264 * g + 0.5 * b + 128.0, 0, 255).astype(np.uint8)
    v = np.clip(0.5 * r - 0.418688 * g - 0.081312 * b + 128.0, 0, 255).astype(np.uint8)

    u_sub = u[0::2, 0::2]
    v_sub = v[0::2, 0::2]
    uv = np.empty((height // 2, width), dtype=np.uint8)
    uv[:, 0::2] = u_sub
    uv[:, 1::2] = v_sub

    nv12 = np.concatenate((y.reshape(-1), uv.reshape(-1)), axis=0)
    return nv12.reshape((1, height * 3 // 2, width, 1))


class RDKX5BPUService:
    """Loads .bin/.hbm models onto RDK X5 Bayes BPU via hbm_runtime."""

    def __init__(self, model_path: Path):
        self.model_path = Path(model_path)
        if not self.model_path.exists():
            raise BPUUnavailableError(f"BPU model not found: {self.model_path}")
        try:
            import hbm_runtime  # type: ignore

            self.rt = hbm_runtime.HB_HBMRuntime(str(self.model_path))
            self.model_name = self.rt.model_names[0]
            self.input_name = self.rt.input_names[self.model_name][0]
            self.input_shape = tuple(self.rt.input_shapes[self.model_name][self.input_name])
            dtype_map = getattr(self.rt, "input_dtypes", {}).get(self.model_name, {})
            self.input_dtype_str = str(dtype_map.get(self.input_name, ""))
            self.is_nv12 = "nv12" in self.input_dtype_str.lower() or "nv12" in self.model_path.name.lower()
        except Exception as exc:
            raise BPUUnavailableError(f"hbm_runtime unavailable: {exc}") from exc

    def _run_tensor(self, tensor: np.ndarray) -> BPUInferenceResult:
        t0 = time.perf_counter()
        raw_out = self.rt.run({self.model_name: {self.input_name: tensor}})
        dt_ms = (time.perf_counter() - t0) * 1000.0
        runtime_samples.record("detect", round(dt_ms, 2))
        out_map = raw_out[self.model_name]
        first_out = next(iter(out_map.values())).ravel()
        top_idx = int(np.argmax(first_out))
        top_score = float(first_out[top_idx])
        return BPUInferenceResult(
            model_name=self.model_name,
            latency_ms=round(dt_ms, 2),
            top_class_idx=top_idx,
            top_score=round(top_score, 4),
            outputs=[{k: list(v.shape) for k, v in out_map.items()}],
        )

    def infer_rgb_array(self, rgb_hwc: np.ndarray) -> BPUInferenceResult:
        h, w = int(self.input_shape[2]), int(self.input_shape[3])
        if self.is_nv12:
            tensor = rgb_to_nv12_tensor(rgb_hwc, w, h)
        else:
            pil = Image.fromarray(rgb_hwc.astype(np.uint8)).convert("RGB").resize((w, h))
            tensor = np.ascontiguousarray(np.asarray(pil, dtype=np.uint8).transpose(2, 0, 1)[None, ...])
        return self._run_tensor(tensor)

    def infer_chw_uint8(self, tensor_nchw: np.ndarray) -> BPUInferenceResult:
        if self.is_nv12 and tensor_nchw.ndim == 4 and tensor_nchw.shape[1] == 3:
            rgb_hwc = np.ascontiguousarray(tensor_nchw[0].transpose(1, 2, 0))
            return self.infer_rgb_array(rgb_hwc)
        return self._run_tensor(tensor_nchw)

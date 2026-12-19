"""AURA-X5 RDK X5 Edge AI Module: BPU YOLO11-Pose Tracker + BPU CLIP Cross-Modal Index (Phase 3).

Provides:
  1. `PoseTracker`: 17-keypoint COCO pose geometry analyzer (head tracking -> MG996R turntable angle,
     sustained slouch/head-down reminder, hand-wave gesture detection).
  2. `CLIPMemoryIndex`: Local 512-dim L2-normalized vector index for offline zero-shot scene matching
     and text-to-image memory retrieval.
  3. `BPUPoseService` & `BPUCLIPService`: Strict `hbm_runtime` BPU wrappers (fail fast with
     `BPUUnavailableError` when .bin/.hbm models or hbm_runtime are absent; zero CPU forgery).
"""
from dataclasses import dataclass, asdict
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np

try:
    from firmware.bpu_vision import BPUUnavailableError, rgb_to_nv12_tensor
except ImportError:  # flat import context (hdmi_server: sys.path[0]=firmware/)
    from bpu_vision import BPUUnavailableError, rgb_to_nv12_tensor

# COCO 17 keypoint indices
KP_NOSE = 0
KP_LEFT_EYE = 1
KP_RIGHT_EYE = 2
KP_LEFT_SHOULDER = 5
KP_RIGHT_SHOULDER = 6
KP_LEFT_WRIST = 9
KP_RIGHT_WRIST = 10


@dataclass
class PoseObservation:
    person_detected: bool
    head_offset_x: float          # -1.0 (far left) .. +1.0 (far right)
    suggested_turntable_deg: int  # Safe clamped 30..150 deg
    slouching: bool
    slouch_duration_sec: float
    posture_alert: bool
    waving: bool
    timestamp: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class PoseTracker:
    """Stateful 17-keypoint COCO pose analyzer for embodied desk interaction."""

    def __init__(
        self,
        slouch_alert_sec: float = 180.0,
        slouch_head_shoulder_ratio: float = 0.14,
        min_kp_conf: float = 0.35,
        turntable_min_deg: int = 30,
        turntable_max_deg: int = 150,
    ):
        self.slouch_alert_sec = slouch_alert_sec
        self.slouch_head_shoulder_ratio = slouch_head_shoulder_ratio
        self.min_kp_conf = min_kp_conf
        self.turntable_min_deg = turntable_min_deg
        self.turntable_max_deg = turntable_max_deg
        self._slouch_start_ts: Optional[float] = None
        self._last_angle: int = 90

    def analyze_keypoints(
        self,
        keypoints: Optional[Sequence[Sequence[float]]],
        frame_width: int = 640,
        frame_height: int = 480,
        now_ts: Optional[float] = None,
    ) -> PoseObservation:
        """Analyze a single person's 17x3 (x, y, conf) keypoints."""
        now = now_ts if now_ts is not None else time.time()
        if not keypoints or len(keypoints) < 11:
            self._slouch_start_ts = None
            return PoseObservation(
                person_detected=False,
                head_offset_x=0.0,
                suggested_turntable_deg=self._last_angle,
                slouching=False,
                slouch_duration_sec=0.0,
                posture_alert=False,
                waving=False,
                timestamp=now,
            )

        def kp(idx: int) -> Optional[Tuple[float, float, float]]:
            pt = keypoints[idx]
            if len(pt) < 3 or float(pt[2]) < self.min_kp_conf:
                return None
            return float(pt[0]), float(pt[1]), float(pt[2])

        nose = kp(KP_NOSE)
        l_sh = kp(KP_LEFT_SHOULDER)
        r_sh = kp(KP_RIGHT_SHOULDER)
        l_wr = kp(KP_LEFT_WRIST)
        r_wr = kp(KP_RIGHT_WRIST)

        # 1. Head horizontal tracking -> smooth MG996R angle in [30, 150]
        head_x = nose[0] if nose else (
            (l_sh[0] + r_sh[0]) * 0.5 if (l_sh and r_sh) else frame_width * 0.5
        )
        offset_x = max(-1.0, min(1.0, (head_x - frame_width * 0.5) / max(frame_width * 0.5, 1.0)))
        # User moves right (+offset) -> robot turns toward user (angle shifts proportionally)
        raw_deg = int(round(90 - offset_x * 45))
        clamped_deg = max(self.turntable_min_deg, min(self.turntable_max_deg, raw_deg))
        # Smooth step to avoid servo jitter
        if abs(clamped_deg - self._last_angle) >= 4:
            self._last_angle = int(round(self._last_angle * 0.6 + clamped_deg * 0.4))

        # 2. Slouch / head-down detection: nose too close to shoulder line
        slouching = False
        if nose and l_sh and r_sh:
            shoulder_y = (l_sh[1] + r_sh[1]) * 0.5
            shoulder_width = max(abs(r_sh[0] - l_sh[0]), frame_width * 0.1)
            # In image coords, smaller y is higher. Upright: shoulder_y - nose_y is large positive.
            vertical_clearance = (shoulder_y - nose[1]) / max(shoulder_width, 1.0)
            if vertical_clearance < self.slouch_head_shoulder_ratio:
                slouching = True

        if slouching:
            if self._slouch_start_ts is None:
                self._slouch_start_ts = now
            slouch_dur = max(0.0, now - self._slouch_start_ts)
        else:
            self._slouch_start_ts = None
            slouch_dur = 0.0

        posture_alert = slouch_dur >= self.slouch_alert_sec

        # 3. Hand-wave / raised hand detection: either wrist clearly above shoulder line
        waving = False
        if l_sh and r_sh:
            shoulder_y = (l_sh[1] + r_sh[1]) * 0.5
            margin = max(frame_height * 0.04, 12.0)
            if (l_wr and l_wr[1] < shoulder_y - margin) or (r_wr and r_wr[1] < shoulder_y - margin):
                waving = True

        return PoseObservation(
            person_detected=True,
            head_offset_x=round(offset_x, 3),
            suggested_turntable_deg=self._last_angle,
            slouching=slouching,
            slouch_duration_sec=round(slouch_dur, 1),
            posture_alert=posture_alert,
            waving=waving,
            timestamp=now,
        )


@dataclass
class CLIPSearchHit:
    item_id: str
    score: float
    label: str
    metadata: Dict[str, Any]


class CLIPMemoryIndex:
    """In-memory + numpy L2-normalized vector index for offline CLIP image/text retrieval."""

    def __init__(self, dim: int = 512):
        self.dim = dim
        self._ids: List[str] = []
        self._labels: List[str] = []
        self._meta: List[Dict[str, Any]] = []
        self._vectors: List[np.ndarray] = []

    @staticmethod
    def _normalize(vec: Sequence[float]) -> np.ndarray:
        arr = np.asarray(vec, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(arr))
        if norm < 1e-8:
            raise ValueError("CLIP embedding vector cannot be zero-norm")
        return arr / norm

    def add_embedding(self, item_id: str, vector: Sequence[float], label: str = "", metadata: Optional[Dict[str, Any]] = None) -> None:
        normed = self._normalize(vector)
        if normed.shape[0] != self.dim:
            raise ValueError(f"Expected CLIP embedding dim {self.dim}, got {normed.shape[0]}")
        self._ids.append(item_id)
        self._labels.append(label)
        self._meta.append(dict(metadata or {}))
        self._vectors.append(normed)

    def search_by_vector(self, query_vector: Sequence[float], top_k: int = 5) -> List[CLIPSearchHit]:
        if not self._vectors:
            return []
        q = self._normalize(query_vector)
        if q.shape[0] != self.dim:
            raise ValueError(f"Expected query dim {self.dim}, got {q.shape[0]}")
        mat = np.stack(self._vectors, axis=0)
        scores = mat @ q
        order = np.argsort(-scores)[: max(1, top_k)]
        return [
            CLIPSearchHit(
                item_id=self._ids[int(i)],
                score=round(float(scores[int(i)]), 4),
                label=self._labels[int(i)],
                metadata=self._meta[int(i)],
            )
            for i in order
        ]

    def __len__(self) -> int:
        return len(self._ids)


class BPUPoseService:
    """Strict RDK X5 Bayes BPU runner for YOLO11-Pose (.bin/.hbm from rdk_model_zoo)."""

    def __init__(self, model_path: Path):
        self.model_path = Path(model_path)
        if not self.model_path.exists():
            raise BPUUnavailableError(f"YOLO11-Pose BPU model not found: {self.model_path}")
        try:
            import hbm_runtime  # type: ignore

            self.rt = hbm_runtime.HB_HBMRuntime(str(self.model_path))
            self.model_name = self.rt.model_names[0]
            self.input_name = self.rt.input_names[self.model_name][0]
            self.input_shape = self.rt.input_shapes[self.model_name][self.input_name]
        except Exception as exc:
            raise BPUUnavailableError(f"RDK X5 hbm_runtime unavailable for Pose: {exc}") from exc

    def infer_raw_outputs(self, rgb_hwc: np.ndarray) -> Tuple[Dict[str, np.ndarray], float]:
        nv12 = rgb_to_nv12_tensor(rgb_hwc, 640, 640)
        t0 = time.perf_counter()
        out = self.rt.run({self.input_name: nv12})
        ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return out[self.model_name], ms


class BPUCLIPService:
    """Strict RDK X5 Bayes BPU runner for CLIP image encoder (.bin/.hbm)."""

    def __init__(self, model_path: Path, input_size: Tuple[int, int] = (224, 224)):
        self.model_path = Path(model_path)
        self.input_size = input_size
        if not self.model_path.exists():
            raise BPUUnavailableError(f"CLIP BPU model not found: {self.model_path}")
        try:
            import hbm_runtime  # type: ignore

            self.rt = hbm_runtime.HB_HBMRuntime(str(self.model_path))
            self.model_name = self.rt.model_names[0]
            self.input_name = self.rt.input_names[self.model_name][0]
        except Exception as exc:
            raise BPUUnavailableError(f"RDK X5 hbm_runtime unavailable for CLIP: {exc}") from exc

    def encode_image(self, rgb_hwc: np.ndarray) -> Tuple[np.ndarray, float]:
        w, h = self.input_size
        nv12 = rgb_to_nv12_tensor(rgb_hwc, w, h)
        t0 = time.perf_counter()
        out = self.rt.run({self.input_name: nv12})
        ms = round((time.perf_counter() - t0) * 1000.0, 2)
        first_tensor = next(iter(out[self.model_name].values()))
        vec = np.asarray(first_tensor, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(vec))
        return (vec / norm if norm > 1e-8 else vec), ms

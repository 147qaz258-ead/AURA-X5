# Copyright (c) 2025 AURA-X5
# YOLO11-Pose BPU pipeline wired into the face_follow frame loop.
# Reuses the official rdk_model_zoo decode path (yolo_pose_utils) so
# box/keypoint decoding matches the reference implementation exactly.

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Dict, Optional

import numpy as np

# Official decode helpers copied from /app/pydev_demo/utils
_UTILS_DIR = Path(__file__).resolve().parent / "yolo_pose_utils"
if str(_UTILS_DIR.parent) not in sys.path:
    sys.path.insert(0, str(_UTILS_DIR.parent))

from yolo_pose_utils import preprocess_utils as pre_utils  # noqa: E402
from yolo_pose_utils import postprocess_utils as post_utils  # noqa: E402

try:
    from firmware.bpu_pose_clip import PoseTracker
except ImportError:
    from bpu_pose_clip import PoseTracker


class YoloPosePipeline:
    """Full YOLO11-Pose BPU pipeline: NV12 preprocess -> BPU -> decode -> PoseTracker.

    Used by face_follow_service._loop on every Nth frame. Falls back to
    disabled (available=False) when the BPU or model is unavailable, so the
    main face-follow path never breaks because of pose.
    """

    def __init__(
        self,
        model_path: str = "/app/pydev_demo/04_pose_sample/01_ultralytics_yolo11_pose/yolo11n_pose_bayese_640x640_nv12.bin",
        score_thres: float = 0.45,
        pose_tracker: Optional[PoseTracker] = None,
    ):
        self.available = False
        self.score_thres = float(score_thres)
        self.conf_thres_raw = -np.log(1 / self.score_thres - 1)
        self.nms_thresh = float(score_thres)
        self.resize_type = 1
        self.reg = 16
        self.strides = [8, 16, 32]
        self.anchor_sizes = [80, 40, 20]
        self.weights_static = np.arange(self.reg, dtype=np.float32)[np.newaxis, np.newaxis, :]
        self.tracker = pose_tracker or PoseTracker()
        self.last_ms = 0.0
        self.last_observation: Optional[Dict] = None
        self.frame_count = 0
        self.person_frames = 0

        try:
            import hbm_runtime  # type: ignore

            self.model = hbm_runtime.HB_HBMRuntime(model_path)
            self.model_name = self.model.model_names[0]
            self.input_names = self.model.input_names[self.model_name]
            self.output_names = self.model.output_names[self.model_name]
            self.input_shapes = self.model.input_shapes[self.model_name]
            self.output_quants = self.model.output_quants[self.model_name]
            self.input_H = self.input_shapes[self.input_names[0]][2]
            self.input_W = self.input_shapes[self.input_names[0]][3]
            self.available = True
            print(
                f"[pose] BPU model loaded: {Path(model_path).name} "
                f"({self.input_W}x{self.input_H})",
                flush=True,
            )
        except Exception as exc:
            print(f"[pose] BPU unavailable, pipeline disabled: {exc}", flush=True)

    # ---- inference -------------------------------------------------
    def infer_bgr(self, bgr: np.ndarray) -> Optional[Dict]:
        """Run the full pipeline on one BGR frame. Returns PoseObservation dict."""
        if not self.available or bgr is None:
            return None
        try:
            h, w = bgr.shape[:2]
            resized = pre_utils.resized_image(bgr, self.input_W, self.input_H, self.resize_type)
            y, uv = pre_utils.bgr_to_nv12_planes(resized)
            nv12 = np.concatenate((y.reshape(-1), uv.reshape(-1)), axis=0)
            nv12 = nv12.reshape((1, self.input_H * 3 // 2, self.input_W, 1))
            t0 = time.perf_counter()
            outputs = self.model.run({self.model_name: {self.input_names[0]: nv12}})
            outputs = outputs[self.model_name]
            self.last_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            fp32_outputs = post_utils.dequantize_outputs(outputs, self.output_quants)
            all_dbboxes, all_scores, all_ids = [], [], []
            all_kpts_xy, all_kpts_score = [], []
            for i, (stride, anchor) in enumerate(zip(self.strides, self.anchor_sizes)):
                cls_key = self.output_names[3 * i]
                box_key = self.output_names[3 * i + 1]
                kpts_key = self.output_names[3 * i + 2]
                scores, ids, valid = post_utils.filter_classification(
                    fp32_outputs[cls_key], self.conf_thres_raw
                )
                dbboxes = post_utils.decode_boxes(
                    fp32_outputs[box_key], valid, anchor, stride, self.weights_static
                )
                kpts_xy, kpts_score = post_utils.decode_kpts(
                    fp32_outputs[kpts_key], valid, anchor, stride
                )
                all_dbboxes.append(dbboxes)
                all_scores.append(scores)
                all_ids.append(ids)
                all_kpts_xy.append(kpts_xy)
                all_kpts_score.append(kpts_score)

            dbboxes = np.concatenate(all_dbboxes, axis=0)
            scores = np.concatenate(all_scores, axis=0)
            ids = np.concatenate(all_ids, axis=0)
            kpts_xy = np.concatenate(all_kpts_xy, axis=0)
            kpts_score = np.concatenate(all_kpts_score, axis=0)
            keep = post_utils.NMS(dbboxes, scores, ids, self.nms_thresh)
            xyxy = post_utils.scale_coords_back(
                dbboxes[keep], w, h, self.input_W, self.input_H, self.resize_type
            )
            kpts_xy, kpts_score = post_utils.scale_keypoints_to_original_image(
                kpts_xy[keep], kpts_score[keep], xyxy,
                w, h, self.input_W, self.input_H, self.resize_type
            )

            self.last_points = []
            self.frame_count += 1
            persons = xyxy.shape[0] if xyxy is not None else 0
            if persons == 0:
                obs = self.tracker.analyze_keypoints(None)
                self.last_observation = obs.to_dict() if obs else None
                return self.last_observation

            self.person_frames += 1
            # First person, best box (NMS keeps highest score first).
            k_xy = np.asarray(kpts_xy[0] if kpts_xy.ndim == 3 else kpts_xy, dtype=np.float32)
            k_sc = np.asarray(
                kpts_score[0] if kpts_score.ndim >= 2 else kpts_score, dtype=np.float32
            ).reshape(-1)
            # Normalize to 0..1 frame coordinates as expected by PoseTracker.
            norm_kp = []
            for j in range(len(k_xy)):
                x, y = float(k_xy[j][0]), float(k_xy[j][1])
                conf = float(k_sc[j]) if j < len(k_sc) else 0.0
                norm_kp.append([x / max(w, 1), y / max(h, 1), conf])
            self.last_points = norm_kp
            obs = self.tracker.analyze_keypoints(norm_kp)
            self.last_observation = obs.to_dict() if obs else None
            return self.last_observation
        except Exception as exc:
            print(f"[pose] infer error: {exc}", flush=True)
            return None

    # ---- status ----------------------------------------------------
    def status(self) -> dict:
        return {
            "available": self.available,
            "bpu_ms": self.last_ms,
            "frames": self.frame_count,
            "person_frames": self.person_frames,
            "observation": self.last_observation,
        }

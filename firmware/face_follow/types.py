"""Shared data types for the face-follow pipeline (no hardware or OpenCV imports)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class Face:
    x: int
    y: int
    w: int
    h: int
    score: float
    roll_deg: Optional[float] = None

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0

    @property
    def area(self) -> int:
        return self.w * self.h

    def as_dict(self) -> dict:
        out = {
            "x": int(self.x),
            "y": int(self.y),
            "w": int(self.w),
            "h": int(self.h),
            "cx": round(self.cx, 1),
            "cy": round(self.cy, 1),
            "score": round(float(self.score), 3),
        }
        if self.roll_deg is not None:
            out["roll_deg"] = round(float(self.roll_deg), 1)
        return out

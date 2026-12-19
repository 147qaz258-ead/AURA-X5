"""TargetTracker: lock one user and keep that identity across frames.

Selection priority: the face closest to the frame centre, weighted by size,
so the person straight ahead wins over bystanders. Once locked, the same
target is followed by nearest-neighbour association; a short occlusion or
detection dropout keeps the track alive instead of re-acquiring a new one.
Centre coordinates are low-pass filtered so box jitter does not reach the servo.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import List, Optional

from .types import Face


@dataclass
class Track:
    track_id: int
    cx: float
    cy: float
    w: float
    h: float
    raw_cx: float
    raw_cy: float
    score: float
    last_seen: float
    hits: int = 1
    lost: bool = False


@dataclass
class TrackerOutput:
    track: Optional[Track]
    candidates: List[Face] = field(default_factory=list)
    state: str = "searching"  # searching | locked | lost
    lost_for: float = 0.0


class TargetTracker:
    def __init__(
        self,
        frame_width: int = 320,
        frame_height: int = 240,
        lost_timeout: float = 1.5,
        max_assoc_dist: float = 120.0,
        smoothing: float = 0.8,
        lock_hits: int = 2,
    ) -> None:
        self.frame_width = frame_width
        self.frame_height = frame_height
        self.lost_timeout = lost_timeout
        self.max_assoc_dist = max_assoc_dist
        self.smoothing = smoothing
        self.lock_hits = lock_hits
        self._track: Optional[Track] = None
        self._next_id = 1
        self._lost_since = 0.0

    def reset(self) -> None:
        self._track = None
        self._lost_since = 0.0

    @property
    def track(self) -> Optional[Track]:
        return self._track

    @property
    def has_target(self) -> bool:
        """True while any track exists (locked or within lost_timeout)."""
        return self._track is not None

    def _pick_primary(self, faces: List[Face]) -> Optional[Face]:
        """Prefer the face nearest the frame centre, with a size tie-breaker."""
        if not faces:
            return None
        fx = self.frame_width / 2.0
        fy = self.frame_height / 2.0
        diag = math.hypot(self.frame_width, self.frame_height) or 1.0
        best = None
        best_cost = float("inf")
        max_area = max(f.area for f in faces) or 1
        for f in faces:
            dist = math.hypot(f.cx - fx, f.cy - fy) / diag
            size_bonus = 0.25 * (f.area / max_area)
            cost = dist - size_bonus
            if cost < best_cost:
                best_cost = cost
                best = f
        return best

    def update(self, faces: List[Face], now: Optional[float] = None) -> TrackerOutput:
        now = now if now is not None else time.monotonic()
        out = TrackerOutput(track=None, candidates=faces)

        if self._track is None:
            primary = self._pick_primary(faces)
            if primary is None:
                out.state = "searching"
                return out
            self._track = Track(
                track_id=self._next_id,
                cx=primary.cx,
                cy=primary.cy,
                w=primary.w,
                h=primary.h,
                raw_cx=primary.cx,
                raw_cy=primary.cy,
                score=primary.score,
                last_seen=now,
                hits=1,
            )
            self._next_id += 1
            self._lost_since = 0.0
            out.track = self._track
            out.state = "locked"
            return out

        # associate with the locked target
        best = None
        best_d = self.max_assoc_dist
        for f in faces:
            d = math.hypot(f.cx - self._track.raw_cx, f.cy - self._track.raw_cy)
            if d < best_d:
                best_d = d
                best = f

        # A lone candidate is most likely the same user who moved fast between
        # frames (4 fps camera, ~140 px jumps are normal). Keep the identity
        # instead of declaring a loss; with several candidates we stay strict
        # so a bystander cannot steal the lock.
        if best is None and len(faces) == 1:
            only = faces[0]
            jump = math.hypot(only.cx - self._track.raw_cx, only.cy - self._track.raw_cy)
            if jump <= self.max_assoc_dist * 2.2:
                best = only

        if best is not None:
            a = self.smoothing
            t = self._track
            t.cx = a * best.cx + (1 - a) * t.cx
            t.cy = a * best.cy + (1 - a) * t.cy
            t.w = a * best.w + (1 - a) * t.w
            t.h = a * best.h + (1 - a) * t.h
            t.raw_cx = best.cx
            t.raw_cy = best.cy
            t.score = best.score
            t.last_seen = now
            t.hits += 1
            t.lost = False
            self._lost_since = 0.0
            out.track = t
            out.state = "locked"
            return out

        # no match this frame
        if self._lost_since == 0.0:
            self._lost_since = now
        lost_for = now - self._lost_since
        if now - self._track.last_seen <= self.lost_timeout:
            self._track.lost = True
            out.track = self._track
            out.state = "lost"
            out.lost_for = lost_for
            return out

        # track expired -> search again
        self._track = None
        self._lost_since = 0.0
        out.state = "searching"
        return out

    def status(self) -> dict:
        t = self._track
        if t is None:
            return {"state": "searching", "track_id": None}
        return {
            "state": "lost" if t.lost else "locked",
            "track_id": t.track_id,
            "cx": round(t.cx, 1),
            "cy": round(t.cy, 1),
            "w": round(t.w, 1),
            "h": round(t.h, 1),
            "score": round(t.score, 3),
            "hits": t.hits,
            "lost_for": round(time.monotonic() - self._lost_since, 2) if self._lost_since else 0.0,
        }

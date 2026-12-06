"""Unit tests for RDK X5 BPU Perception Service (SHA-256 contract, tiling, and BPU fail-fast)."""
import hashlib
import io
from pathlib import Path
import sys
import unittest
from PIL import Image

SVC_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SVC_ROOT))

from app.bpu_engine import plan_tiles
from app.main import PerceptionServiceCore, handle_frame_request


def _make_jpeg_bytes(w: int = 1280, h: int = 720) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (20, 40, 80)).save(buf, format="JPEG")
    return buf.getvalue()


class TestRDKPerceptionService(unittest.TestCase):
    def test_640_tile_planner_covers_high_res_frame(self):
        tiles = plan_tiles(2560, 1440, tile_size=640, stride=512)
        self.assertGreaterEqual(len(tiles), 12)
        self.assertEqual((tiles[0].x0, tiles[0].y0), (0, 0))
        self.assertEqual((tiles[-1].x1, tiles[-1].y1), (2560, 1440))

    def test_sha256_mismatch_returns_422(self):
        core = PerceptionServiceCore(model_path=Path("/nonexistent/model.bin"))
        jpg = _make_jpeg_bytes(320, 240)
        code, body = handle_frame_request(core, jpg, "frame-001", "0" * 64)
        self.assertEqual(code, 422)
        self.assertEqual(body["error_code"], "FRAME_HASH_MISMATCH")

    def test_missing_bpu_fails_fast_with_503_no_cpu_fallback(self):
        core = PerceptionServiceCore(model_path=Path("/nonexistent/model.bin"))
        h = core.health()
        self.assertEqual(h["board"], "rdk-x5")
        self.assertFalse(h["bpu_available"])

        jpg = _make_jpeg_bytes(320, 240)
        sha = hashlib.sha256(jpg).hexdigest()
        code, body = handle_frame_request(core, jpg, "frame-002", sha)
        self.assertEqual(code, 503)
        self.assertEqual(body["error_code"], "BPU_UNAVAILABLE")

        m = core.metrics()
        self.assertEqual(m["total_requests"], 1)
        self.assertEqual(m["failure_count"], 1)
        self.assertEqual(m["success_count"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

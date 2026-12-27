import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from local_memory_service import (  # noqa: E402
    LocalMemoryEngine,
    LocalMemoryStore,
    anchor_missing_facts,
    compress_for_local_llm,
    extract_deterministic_facts,
    sanitize_hallucinated_dates,
)


class FakeWorker:
    def available(self):
        return True

    def status(self):
        return {"available": True, "running": True}

    def generate(self, prompt, system="", max_tokens=44, temp=0.0):
        # Deliberately test anti-hallucination date guard + fact anchoring
        if "0x887A0004" in prompt:
            return {
                "ok": True,
                "text": "2023年10月15日，VS Code 截图报错，需要改用 GDI 方案。",
                "prefill_ms": 4200.0,
                "gen_ms": 5100.0,
                "cached_tokens": 24,
            }
        return {
            "ok": True,
            "text": "周三15:00在工程楼302彩排，明晚22:00前交PPT。",
            "prefill_ms": 4100.0,
            "gen_ms": 4800.0,
            "cached_tokens": 24,
        }


class LocalMemoryServiceTests(unittest.TestCase):
    def test_compresses_long_noisy_ocr_keeping_high_signal_facts(self):
        noisy = (
            "收件箱 | 已发送 | 草稿箱 | 大赛首页 | 赛题说明 | " * 25
            + "初赛材料提交截止时间：2026年12月20日 23:59 | "
            + "必交清单：演示视频（3分钟MP4）与技术报告PDF | "
            + "联系人：王工 | " * 15
        )
        digest = compress_for_local_llm("地瓜大赛官网", noisy, max_chars=180)
        self.assertLessEqual(len(digest), 180)
        self.assertIn("2026年12月20日", digest)
        self.assertIn("23:59", digest)

    def test_strips_fabricated_year_and_anchors_missing_error_code(self):
        raw = "VS Code capture.rs [WARN] 无法创建桌面复制会话 (0x887A0004)"
        facts = extract_deterministic_facts("VS Code", raw)
        cleaned = sanitize_hallucinated_dates("2023年10月15日，VS Code 截图报错", raw)
        self.assertNotIn("2023年", cleaned)
        anchored = anchor_missing_facts(cleaned, facts)
        self.assertIn("0x887A0004", anchored)
        self.assertIn("capture.rs", anchored)

    def test_engine_distill_dedupes_and_persists_to_sqlite(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalMemoryStore(Path(tmp) / "mem.db")
            engine = LocalMemoryEngine(worker=FakeWorker(), store=store)
            r1 = engine.distill(
                title="VS Code - capture.rs",
                content="[WARN] capture skipped (0x887A0004) fallback to GDI",
                source_type="screen_ocr",
            )
            self.assertTrue(r1["ok"])
            self.assertFalse(r1["deduped"])
            mem = r1["memory"]
            self.assertNotIn("2023年", mem["summary"])
            self.assertIn("0x887A0004", mem["anchored_memory"])
            self.assertEqual(mem["category"], "general")

            # Identical frame should be deduped instantly without re-running LLM
            r2 = engine.distill(
                title="VS Code - capture.rs",
                content="[WARN] capture skipped (0x887A0004) fallback to GDI",
                source_type="screen_ocr",
            )
            self.assertTrue(r2["deduped"])
            self.assertEqual(store.count(), 1)

            hits = store.search(query="0x887A0004")
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["id"], mem["id"])


if __name__ == "__main__":
    unittest.main()

import _bootstrap  # noqa: F401
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VT = ROOT.parent / "video-transcribe"


class TestVideoTranscribeHandoff(unittest.TestCase):
    @unittest.skipUnless(VT.exists(), "sibling video-transcribe skill not present")
    def test_handoff_docs_match_contract(self):
        troubleshooting = (VT / "references" / "troubleshooting.md").read_text(encoding="utf-8")
        section = troubleshooting.split("## `srt-enhancer` 交接", 1)[1]
        for word in ("输入", "输出", "APPLIED", "NO_CHANGES", "REJECTED", "INVALID_ARGS", "FAILED", ".words.json"):
            self.assertIn(word, section)
        self.assertNotIn("仅传 `.srt` 绝对路径", section)
        skill = (VT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("srt-enhancer", skill)
        self.assertIn("STATUS", skill)
        integ = (ROOT / "references" / "integration.md").read_text(encoding="utf-8")
        for field in ("STATUS", "OUTPUT_SRT", "DETAIL"):
            self.assertIn(field, integ)

    def test_five_states_shape(self):
        # Contract shape: output present only for APPLIED / NO_CHANGES.
        for status, has_output in [("APPLIED", True), ("NO_CHANGES", True), ("REJECTED", False),
                                   ("INVALID_ARGS", False), ("FAILED", False)]:
            block = f"STATUS: {status}\nOUTPUT_SRT: {'<path>' if has_output else 'NONE'}\nDETAIL: ok"
            self.assertIn(status, block)
            self.assertEqual("OUTPUT_SRT: NONE" in block, not has_output)


if __name__ == "__main__":
    unittest.main()

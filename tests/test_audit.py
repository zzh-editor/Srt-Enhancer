import _bootstrap  # noqa: F401
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from srte.audit import run_audit
from srte.cli import main
from srte.srt_io import parse_srt_text


def _srt(text: str, num: int = 1, timing: str = "00:00:00,000 --> 00:00:01,000") -> str:
    return f"{num}\n{timing}\n{text}\n"


class TestAudit(unittest.TestCase):
    def _run_cli(self, argv):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue()

    def test_warning_only_dot_chain_does_not_fail_audit(self):
        with tempfile.TemporaryDirectory() as directory:
            raw = Path(directory) / "raw.srt"
            enhanced = Path(directory) / "enhanced.srt"
            raw.write_text(_srt("foo.bar.baz"), encoding="utf-8")
            enhanced.write_text(_srt("foo.bar.qux"), encoding="utf-8")
            code, output = self._run_cli(["audit", str(enhanced), "--raw", str(raw)])
            self.assertEqual(code, 0)
            self.assertIn('"status": "ok"', output)

    def test_error_signal_fails_audit(self):
        with tempfile.TemporaryDirectory() as directory:
            enhanced = Path(directory) / "enhanced.srt"
            enhanced.write_text(_srt("whatEVr"), encoding="utf-8")
            code, output = self._run_cli(["audit", str(enhanced)])
            self.assertEqual(code, 1)
            self.assertIn("whatEVr", output)

    def test_structural_change_is_error(self):
        raw = parse_srt_text("1\n00:00:00,000 --> 00:00:01,000\n原文\n")
        out = parse_srt_text("1\n00:00:00,500 --> 00:00:01,000\n改后\n")
        result = run_audit(out, raw_doc=raw)
        self.assertTrue(any(e.get("code") == "TIMING_CHANGED" for e in result["errors"]))
        self.assertEqual(result["status"], "error")

    def test_cue_count_change_is_error(self):
        raw = parse_srt_text("1\n00:00:00,000 --> 00:00:01,000\n原文\n")
        out = parse_srt_text("1\n00:00:00,000 --> 00:00:01,000\n原文\n\n2\n00:00:01,000 --> 00:00:02,000\n多出\n")
        result = run_audit(out, raw_doc=raw)
        self.assertTrue(any(e.get("code") == "CUE_COUNT_CHANGED" for e in result["errors"]))

    def test_word_inside_warning_from_mapping_keys(self):
        doc = parse_srt_text("1\n00:00:00,000 --> 00:00:01,000\nwidths\n")
        result = run_audit(doc, mapping_keys=["width"])
        self.assertEqual(result["warnings"], [])  # width is skipped as noisy
        result = run_audit(doc, mapping_keys=["wid"])
        self.assertEqual(len(result["warnings"]), 1)


if __name__ == "__main__":
    unittest.main()

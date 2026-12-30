import _bootstrap  # noqa: F401
import json
import tempfile
import unittest
from pathlib import Path

from srte.segmentation import build_segmented_cues, fmt_ms
from srte.srt_io import SrtError, parse_srt_text


class TestSegmentation(unittest.TestCase):
    def setUp(self):
        self.doc = parse_srt_text(
            "1\n00:00:00,000 --> 00:00:01,000\n你好世界\n\n2\n00:00:01,200 --> 00:00:01,800\n再见\n")
        self.words = [
            {"start": 0, "end": 1, "text": "你好世界", "words": [
                {"word": "你好", "start": 0.0, "end": 0.5}, {"word": "世界", "start": 0.5, "end": 1.0}]},
            {"start": 1.2, "end": 1.8, "text": "再见", "words": [{"word": "再见", "start": 1.2, "end": 1.8}]}]

    def test_merge_and_split_with_words(self):
        with tempfile.TemporaryDirectory() as d:
            wp = Path(d) / "w.json"; wp.write_text(json.dumps(self.words, ensure_ascii=False), encoding="utf-8")
            proposal = {"schema": "srte-segmentation/v1", "cues": [{"text": "你好"}, {"text": "世界再见"}]}
            cues, meta = build_segmented_cues(self.doc.cues, proposal, str(wp))
            self.assertEqual([c.text for c in cues], ["你好", "世界再见"])
            self.assertEqual([(c.start_ms, c.end_ms) for c in cues], [(0, 500), (500, 1800)])
            self.assertEqual(cues[0].timing_raw, "00:00:00,000 --> 00:00:00,500")
            self.assertTrue(all(cage.number_raw == str(i + 1) for i, cage in enumerate(cues)))

    def test_text_mismatch_and_boundary_errors(self):
        with tempfile.TemporaryDirectory() as d:
            wp = Path(d) / "w.json"; wp.write_text(json.dumps(self.words, ensure_ascii=False), encoding="utf-8")
            bad = {"schema": "srte-segmentation/v1", "cues": [{"text": "你好"}, {"text": "世界"}]}
            with self.assertRaises(SrtError) as ctx:
                build_segmented_cues(self.doc.cues, bad, str(wp))
            self.assertEqual(ctx.exception.code, "WORDS_ALIGNMENT_FAILED")
            # word "你好世界"? make token longer to test inside-word boundary
            words2 = [{"start": 0, "end": 1, "text": "你好世界", "words": [{"word": "你好世界", "start": 0, "end": 1}]},
                      {"start": 1.2, "end": 1.8, "text": "再见", "words": [{"word": "再见", "start": 1.2, "end": 1.8}]}]
            wp.write_text(json.dumps(words2, ensure_ascii=False), encoding="utf-8")
            inside = {"schema": "srte-segmentation/v1", "cues": [{"text": "你好"}, {"text": "世界再见"}]}
            with self.assertRaises(SrtError) as ctx:
                build_segmented_cues(self.doc.cues, inside, str(wp))
            self.assertEqual(ctx.exception.code, "SEGMENTATION_ALIGNMENT_FAILED")

    def test_without_words_only_whole_cue_merge(self):
        proposal = {"schema": "srte-segmentation/v1", "cues": [{"text": "你好世界再见"}]}
        cues, meta = build_segmented_cues(self.doc.cues, proposal, None)
        self.assertEqual(cues[0].text, "你好世界再见")
        self.assertEqual((cues[0].start_ms, cues[0].end_ms), (0, 1800))
        split = {"schema": "srte-segmentation/v1", "cues": [{"text": "你好"}, {"text": "世界再见"}]}
        with self.assertRaises(SrtError) as ctx:
            build_segmented_cues(self.doc.cues, split, None)
        self.assertEqual(ctx.exception.code, "SEGMENTATION_REQUIRES_WORDS")
        bad = {"schema": "srte-segmentation/v1", "cues": [{"text": "完全不同"}]}
        with self.assertRaises(SrtError) as ctx:
            build_segmented_cues(self.doc.cues, bad, None)
        self.assertEqual(ctx.exception.code, "WORDS_ALIGNMENT_FAILED")

    def test_ascii_boundary_gets_space_on_merge(self):
        doc = parse_srt_text("1\n00:00:00,000 --> 00:00:00,500\n3D\n\n2\n00:00:00,500 --> 00:00:01,000\nMaya\n")
        cues, _ = build_segmented_cues(doc.cues, {"schema": "srte-segmentation/v1", "cues": [{"text": "3DMaya"}]}, None)
        self.assertEqual(cues[0].text, "3D Maya")

    def test_hard_limits_reject_aggressive_proposal(self):
        text = "\n\n".join(f"{i}\n00:00:0{i-1},000 --> 00:00:0{i},000\n字幕{i}" for i in range(1, 7))
        doc = parse_srt_text(text)
        merge_all = {"schema": "srte-segmentation/v1", "cues": [{"text": "字幕1字幕2"}, {"text": "字幕3字幕4"}, {"text": "字幕5字幕6"}]}
        with self.assertRaises(SrtError) as ctx:
            build_segmented_cues(doc.cues, merge_all, None)
        self.assertEqual(ctx.exception.code, "SEGMENTATION_LIMIT_EXCEEDED")
        # width limit
        long_doc = parse_srt_text("1\n00:00:00,000 --> 00:00:01,000\n" + "字" * 25 + "\n")
        with self.assertRaises(SrtError) as ctx:
            build_segmented_cues(long_doc.cues, {"schema": "srte-segmentation/v1", "cues": [{"text": "字" * 25}]}, None)
        self.assertEqual(ctx.exception.code, "SEGMENTATION_LIMIT_EXCEEDED")
        # duration limit
        slow_doc = parse_srt_text("1\n00:00:00,000 --> 00:00:05,000\n字幕\n")
        with self.assertRaises(SrtError) as ctx:
            build_segmented_cues(slow_doc.cues, {"schema": "srte-segmentation/v1", "cues": [{"text": "字幕"}]}, None)
        self.assertEqual(ctx.exception.code, "SEGMENTATION_LIMIT_EXCEEDED")
        # source span limit
        span_doc = parse_srt_text("1\n00:00:00,000 --> 00:00:00,500\n甲\n\n2\n00:00:00,500 --> 00:00:01,000\n乙\n\n3\n00:00:01,000 --> 00:00:01,500\n丙\n")
        with self.assertRaises(SrtError) as ctx:
            build_segmented_cues(span_doc.cues, {"schema": "srte-segmentation/v1", "cues": [{"text": "甲乙丙"}]}, None)
        self.assertEqual(ctx.exception.code, "SEGMENTATION_LIMIT_EXCEEDED")


if __name__ == "__main__":
    unittest.main()

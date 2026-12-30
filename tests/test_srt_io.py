import _bootstrap  # noqa: F401
import tempfile
import unittest
from pathlib import Path

from srte.srt_io import (
    OutputExistsError,
    SrtParseError,
    atomic_write_text,
    format_srt,
    parse_srt_bytes,
    parse_srt_text,
    read_srt,
)


class TestSrtParsing(unittest.TestCase):
    def test_bom_multiline_and_roundtrip(self):
        raw = (
            b"\xef\xbb\xbf1\r\n00:00:00,000 --> 00:00:01,500\r\n\xe7\xac\xac\xe4\xb8\x80\xe8\xa1\x8c\r\n"
            b"\xe7\xac\xac\xe4\xba\x8c\xe8\xa1\x8c\r\n\r\n2\r\n00:00:02,000 --> 00:00:03,250\r\nHello\r\n"
        )
        doc = parse_srt_bytes(raw)
        self.assertEqual(doc.encoding, "utf-8-sig")
        self.assertEqual(len(doc.cues), 2)
        self.assertEqual(doc.cues[0].lines, ["第一行", "第二行"])
        self.assertEqual(doc.cues[0].start_ms, 0)
        self.assertEqual(doc.cues[0].end_ms, 1500)
        self.assertEqual(doc.cues[1].number_raw, "2")
        self.assertEqual(doc.cues[1].timing_raw, "00:00:02,000 --> 00:00:03,250")
        roundtrip = parse_srt_text(format_srt(doc.cues))
        self.assertEqual(len(roundtrip.cues), 2)
        self.assertEqual(roundtrip.cues[0].lines, ["第一行", "第二行"])
        self.assertEqual(roundtrip.cues[0].timing_raw, "00:00:00,000 --> 00:00:01,500")

    def test_gb18030_encoding(self):
        raw = "1\n00:00:00,000 --> 00:00:01,000\n中文字幕\n".encode("gb18030")
        doc = parse_srt_bytes(raw)
        self.assertEqual(doc.encoding, "gb18030")
        self.assertEqual(doc.cues[0].text, "中文字幕")

    def test_preserves_original_number_and_dot_timestamp(self):
        doc = parse_srt_text("007\n00:00:01.000 --> 00:00:02.500\n文本\n")
        self.assertEqual(doc.cues[0].number_raw, "007")
        self.assertIn("00:00:01.000 --> 00:00:02.500", format_srt(doc.cues))

    def test_parse_errors_include_line(self):
        with self.assertRaises(SrtParseError) as ctx:
            parse_srt_text("1\nbad timing\ntext\n")
        self.assertEqual(ctx.exception.code, "INVALID_TIMESTAMP")
        self.assertEqual(ctx.exception.line, 2)
        with self.assertRaises(SrtParseError) as ctx:
            parse_srt_text("abc\n00:00:00,000 --> 00:00:01,000\ntext\n")
        self.assertEqual(ctx.exception.code, "EXPECTED_INDEX")
        self.assertEqual(ctx.exception.line, 1)
        with self.assertRaises(SrtParseError) as ctx:
            parse_srt_text("1\n00:00:00,000 --> 00:00:01,000\n\n")
        self.assertEqual(ctx.exception.code, "MISSING_TEXT")
        with self.assertRaises(SrtParseError) as ctx:
            parse_srt_text("1\n00:00:02,000 --> 00:00:01,000\ntext\n")
        self.assertEqual(ctx.exception.code, "TIMESTAMP_ORDER")

    def test_empty_file_is_error(self):
        with self.assertRaises(SrtParseError) as ctx:
            parse_srt_text("\n\n")
        self.assertEqual(ctx.exception.code, "EMPTY_SRT")


class TestAtomicWrite(unittest.TestCase):
    def test_no_overwrite_and_atomic_replace(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "out.srt"
            atomic_write_text(target, "first", overwrite=False)
            self.assertEqual(target.read_text(encoding="utf-8"), "first")
            with self.assertRaises(OutputExistsError):
                atomic_write_text(target, "second", overwrite=False)
            self.assertEqual(target.read_text(encoding="utf-8"), "first")
            atomic_write_text(target, "second", overwrite=True)
            self.assertEqual(target.read_text(encoding="utf-8"), "second")
            leftovers = [p for p in Path(directory).iterdir() if p.name.startswith(".srte-")]
            self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()

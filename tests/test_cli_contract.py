import _bootstrap  # noqa: F401
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from srte.cli import build_parser, main


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    try:
        payload = json.loads(out.getvalue())
    except Exception:
        payload = None
    return code, payload, out.getvalue(), err.getvalue()


def write_srt(d, name, text, timing="00:00:00,000 --> 00:00:01,000"):
    p = Path(d) / name
    p.write_text(f"1\n{timing}\n{text}\n", encoding="utf-8")
    return p


class TestCliContract(unittest.TestCase):
    def test_check_error_and_success(self):
        with tempfile.TemporaryDirectory() as d:
            good = write_srt(d, "good.srt", "你好")
            code, payload, _, _ = _run(["check", str(good)])
            self.assertEqual(code, 0); self.assertEqual(payload["status"], "ok")
            bad = Path(d) / "bad.srt"; bad.write_text("1\nbad\nx\n", encoding="utf-8")
            code, payload, _, _ = _run(["check", str(bad)])
            self.assertEqual(code, 2); self.assertEqual(payload["status"], "INVALID_ARGS")
            self.assertEqual(payload["reason_code"], "INVALID_TIMESTAMP"); self.assertEqual(payload["line"], 2)

    def test_plan_overrides_scratch_and_apply(self):
        with tempfile.TemporaryDirectory() as d:
            src = write_srt(d, "a.srt", "嗯Python编程")
            scratch = Path(d) / "scratch"
            code, payload, _, _ = _run(["plan", str(src), "--packs", "general", "--scratch-dir", str(scratch),
                                        "--mixed-typesetting", "off", "--title-marking", "on"])
            self.assertEqual(code, 0)
            plan_file = scratch / "plan.json"
            self.assertTrue(plan_file.exists())
            self.assertEqual(payload["report"]["preferences"]["sources"]["mixed_typesetting"], "override")
            self.assertFalse(any(c["rule"] == "spacing" for c in payload["changes"]))
            # default apply
            code, payload, _, _ = _run(["apply", str(plan_file)])
            self.assertEqual(code, 0); self.assertEqual(payload["status"], "APPLIED")
            self.assertTrue(Path(payload["output"]).exists())
            # second apply -> OUTPUT_EXISTS failed exit 3
            code, payload, _, _ = _run(["apply", str(plan_file)])
            self.assertEqual(code, 3); self.assertEqual(payload["status"], "FAILED")
            self.assertEqual(payload["reason_code"], "OUTPUT_EXISTS")
            # stale -> exit 4
            src.write_text("1\n00:00:00,000 --> 00:00:01,000\n嗯改过\n", encoding="utf-8")
            code, payload, _, _ = _run(["apply", str(plan_file), "--overwrite"])
            self.assertEqual(code, 4); self.assertEqual(payload["reason_code"], "PLAN_STALE")

    def test_rejected_and_no_changes_and_tamper(self):
        with tempfile.TemporaryDirectory() as d:
            src = write_srt(d, "r.srt", "这个公寓上面有问题")
            edits = [{"cue": 1, "from": "公寓上面", "to": "公网上面", "type": "asr_correction",
                      "confidence": "homophone_context"}]
            edit_file = Path(d) / "edits.json"; edit_file.write_text(json.dumps(edits, ensure_ascii=False), encoding="utf-8")
            plan_file = Path(d) / "plan.json"
            code, payload, _, _ = _run(["plan", str(src), "--packs", "general",
                                        "--ai-edits", str(edit_file), "--save", str(plan_file)])
            self.assertEqual(code, 0)
            code, payload, _, _ = _run(["apply", str(plan_file)])
            self.assertEqual(code, 0); self.assertEqual(payload["status"], "REJECTED")
            self.assertEqual(payload["output"], None)
            # tamper confidence key
            plan = json.loads(plan_file.read_text(encoding="utf-8"))
            plan["changes"][0]["confidence_key"] = "table_exact"
            plan_file.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            code, payload, _, _ = _run(["apply", str(plan_file)])
            self.assertEqual(code, 2); self.assertEqual(payload["status"], "INVALID_ARGS")
            self.assertEqual(payload["reason_code"], "INVALID_PLAN")

    def test_lookup_base64_and_packs(self):
        import base64
        b64 = base64.b64encode(json.dumps(["Owatch", "Rodin"], ensure_ascii=False).encode("utf-8")).decode("ascii")
        code, payload, _, _ = _run(["lookup", "--terms-base64", b64, "--packs", "realtime-game"])
        self.assertEqual(code, 0)
        self.assertEqual([x["status"] for x in payload["results"]], ["asr_match", "unmatched"])
        self.assertEqual(payload["results"][0]["resolved"], "Overwatch")
        code, payload, _, _ = _run(["packs"])
        self.assertEqual(code, 0); self.assertEqual(len(payload["packs"]), 6)

    def test_export_import_cli(self):
        with tempfile.TemporaryDirectory() as d:
            ws = Path(d)
            code, _, _, _ = _run(["config", "init", "--scope", "workspace", "--workspace-dir", str(ws),
                                  "--set", "mixed_typesetting=false"])
            self.assertEqual(code, 0)
            code, _, _, _ = _run(["glossary", "add-gloss", "Maya", "三维动画软件",
                                  "--scope", "workspace", "--workspace-dir", str(ws)])
            self.assertEqual(code, 0)
            dest = Path(d) / "out.json"
            code, payload, _, _ = _run(["export", str(dest), "--scope", "workspace", "--workspace-dir", str(ws)])
            self.assertEqual(code, 0); self.assertTrue(dest.exists())
            other = Path(d) / "other"
            code, payload, _, _ = _run(["import", str(dest), "--scope", "workspace", "--workspace-dir", str(other)])
            self.assertEqual(code, 0); self.assertEqual(payload["mode"], "merge")
            code, payload, _, _ = _run(["config", "show", "--workspace-dir", str(other)])
            self.assertFalse(payload["config"]["mixed_typesetting"])


if __name__ == "__main__":
    unittest.main()

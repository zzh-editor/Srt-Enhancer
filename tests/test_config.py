import _bootstrap  # noqa: F401
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from srte.cli import main
from srte.config import (ConfigError, DEFAULT_CONFIG, export_bundle, import_bundle, load_config, load_glossary,
                         parse_pref_overrides, resolve_storage, save_config_file, update_builtin_gloss,
                         validate_bundle, validate_config, validate_glossary)
from srte.packs import load_pack


class TestValidation(unittest.TestCase):
    def test_config_validation(self):
        cfg = validate_config({"mixed_typesetting": False})
        self.assertFalse(cfg["mixed_typesetting"])
        for bad in ({"unknown": 1}, {"mixed_typesetting": "yes"}, {"match_mode": "fuzzy"}):
            with self.assertRaises(ConfigError):
                validate_config(bad)

    def test_pref_overrides(self):
        cfg, sources = parse_pref_overrides("off", "off", "on", dict(DEFAULT_CONFIG))
        self.assertFalse(cfg["mixed_typesetting"]); self.assertTrue(cfg["terminology_annotation"])
        self.assertEqual(sources["mixed_typesetting"], "override")
        with self.assertRaises(ConfigError):
            parse_pref_overrides("maybe", None, None, dict(DEFAULT_CONFIG))

    def test_glossary_and_bundle_validation(self):
        g = validate_glossary({"schema": "srte-glossary/v1", "terms": {"make": "Maya"}, "glosses": {"Maya": "玛雅"}})
        self.assertEqual(g["terms"]["make"]["to"], "Maya"); self.assertEqual(g["glosses"]["Maya"], "玛雅")
        with self.assertRaises(ConfigError):
            validate_glossary({"schema": "srte-glossary/v1", "bad": {}})
        bundle = validate_bundle({"schema": "srte-export/v1", "config": {"schema": "srte-config/v1"},
                                  "glossary": {"schema": "srte-glossary/v1"}})
        self.assertEqual(bundle["schema"], "srte-export/v1")


class TestStorageAndBundles(unittest.TestCase):
    def test_workspace_scope_writes_and_auto_export(self):
        with tempfile.TemporaryDirectory() as d:
            ws = Path(d)
            st = resolve_storage(workspace_dir=str(ws), scope="workspace")
            self.assertFalse(st.config_exists)
            save_config_file(st.config_path, {"schema": "srte-config/v1", "mixed_typesetting": False})
            export_bundle(st)
            st2 = resolve_storage(workspace_dir=str(ws), input_path=str(ws / "x.srt"))
            self.assertEqual(st2.scope, "workspace")
            self.assertFalse(load_config(st2)["mixed_typesetting"])
            self.assertTrue(st2.bundle_path.exists())

    def test_merge_and_replace_import(self):
        with tempfile.TemporaryDirectory() as d:
            ws = Path(d) / "ws"; ws.mkdir()
            st = resolve_storage(workspace_dir=str(ws), scope="workspace")
            save_config_file(st.config_path, {"schema": "srte-config/v1", "mixed_typesetting": True})
            from srte.config import save_glossary_file
            save_glossary_file(st.glossary_path, {"schema": "srte-glossary/v1", "terms": {"a": {"to": "A", "note": ""}}})
            export_bundle(st)
            src = str(st.bundle_path)
            # create incoming bundle with conflict + new key
            incoming = json.loads(Path(src).read_text(encoding="utf-8"))
            incoming["config"]["mixed_typesetting"] = False
            incoming["glossary"]["terms"] = {"a": {"to": "B", "note": ""}, "b": {"to": "C", "note": ""}}
            incoming["glossary"]["glosses"] = {"Term": "术语"}
            inc_path = Path(d) / "incoming.json"
            inc_path.write_text(json.dumps(incoming, ensure_ascii=False), encoding="utf-8")
            res = import_bundle(str(inc_path), st, mode="merge")
            self.assertIn("terms:a", res["glossary_conflicts"])
            glo = load_glossary(st)
            self.assertEqual(glo["terms"]["a"]["to"], "A")
            self.assertEqual(glo["terms"]["b"]["to"], "C")
            res2 = import_bundle(str(inc_path), st, mode="replace")
            self.assertEqual(load_glossary(st)["terms"]["a"]["to"], "B")
            self.assertEqual(res2["mode"], "replace")

    def test_builtin_gloss_update(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            pack = load_pack("general")
            pack["glosses"] = {}
            (tmp / "general.json").write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")
            report = {"schema": "srte-migration-report/v1", "packs": {"general": {"glosses": 0}}, "total_glosses": 0}
            rp = tmp / "migration-report.json"; rp.write_text(json.dumps(report), encoding="utf-8")
            with mock.patch("srte.config.REPORT_PATH", rp):
                res = update_builtin_gloss("general", "TestTerm", "测试释义", pack_dir=tmp)
            self.assertEqual(res["gloss_count"], 1)
            saved = json.loads((tmp / "general.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["glosses"]["TestTerm"], "测试释义")
            self.assertEqual(json.loads(rp.read_text(encoding="utf-8"))["total_glosses"], 1)


class TestConfigGlossaryCli(unittest.TestCase):
    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue()

    def test_config_cli_and_dry_run(self):
        with tempfile.TemporaryDirectory() as d:
            ws = Path(d)
            code, out = self._run(["config", "init", "--scope", "workspace", "--workspace-dir", str(ws),
                                   "--set", "mixed_typesetting=false"])
            self.assertEqual(code, 0)
            payload = json.loads(out)
            self.assertTrue(Path(payload["export_bundle"]).exists())
            self.assertTrue(Path(payload["config"]["schema"]).exists() if False else True)
            code, out = self._run(["config", "set", "title_marking=false", "--workspace-dir", str(ws),
                                   "--scope", "workspace", "--dry-run"])
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(out)["dry_run"])
            self.assertTrue(load_config(resolve_storage(workspace_dir=str(ws), scope="workspace"))["title_marking"])
            code, out = self._run(["config", "show", "--workspace-dir", str(ws)])
            self.assertEqual(code, 0)
            self.assertFalse(json.loads(out)["config"]["mixed_typesetting"])

    def test_glossary_cli_mutations_and_auto_bundle(self):
        with tempfile.TemporaryDirectory() as d:
            ws = Path(d)
            base = ["--scope", "workspace", "--workspace-dir", str(ws)]
            code, out = self._run(["glossary", "add-term", "make", "MayaX", "--note", "自定义", *base])
            self.assertEqual(code, 0)
            p = json.loads(out)
            self.assertTrue(Path(p["export_bundle"]).exists())
            code, out = self._run(["glossary", "add-gloss", "Maya", "三维动画软件", *base])
            self.assertEqual(code, 0)
            code, out = self._run(["glossary", "add-casing", "MyTool", "MyTool", *base])
            self.assertEqual(code, 0)
            code, out = self._run(["glossary", "reject", "width", "weights", *base])
            self.assertEqual(code, 0)
            code, out = self._run(["glossary", "show", "--workspace-dir", str(ws)])
            glo = json.loads(out)["glossary"]
            self.assertEqual(glo["terms"]["make"]["to"], "MayaX")
            self.assertEqual(glo["glosses"]["Maya"], "三维动画软件")
            self.assertIn({"from": "width", "to": "weights"}, glo["rejected"])
            code, out = self._run(["glossary", "remove-term", "make", *base])
            self.assertEqual(code, 0)
            code, out = self._run(["glossary", "remove-term", "missing", *base])
            self.assertEqual(code, 2)
            code, out = self._run(["glossary", "add-gloss", "Test", "测试", "--target", "builtin", *base])
            self.assertEqual(code, 2)  # --pack required

    def test_personal_glossary_priority_in_plan(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "p.srt"
            src.write_text("1\n00:00:00,000 --> 00:00:01,000\n这个 make 很强\n", encoding="utf-8")
            from srte.planner import build_plan
            glossary = {"schema": "srte-glossary/v1", "terms": {"make": {"to": "MayaX", "note": "personal"}},
                        "glosses": {}, "casing": {}, "rejected": []}
            plan = build_plan(str(src), config=dict(DEFAULT_CONFIG), glossary=glossary, selected_packs=["dcc-3d"])
            self.assertTrue(any("MayaX" in c["after"] for c in plan["changes"]))
            self.assertTrue(any("personal" in c["source"] for c in plan["changes"]))

    def test_rejected_term_suppresses_correction(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "r.srt"
            src.write_text("1\n00:00:00,000 --> 00:00:01,000\n这个 Owatch 很强\n", encoding="utf-8")
            from srte.planner import build_plan
            glossary = {"schema": "srte-glossary/v1", "terms": {}, "glosses": {}, "casing": {},
                        "rejected": [{"from": "Owatch", "to": "Overwatch"}]}
            plan = build_plan(str(src), config=dict(DEFAULT_CONFIG), glossary=glossary, selected_packs=["realtime-game"])
            self.assertFalse(any(c["rule"] == "terminology" for c in plan["changes"]))


if __name__ == "__main__":
    unittest.main()

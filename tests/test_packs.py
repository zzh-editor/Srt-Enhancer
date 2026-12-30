import json
import tempfile
import unittest
from pathlib import Path

from srte.packs import (PACK_IDS, PackBundle, PackError, apply_glossary, load_all_packs, load_pack,
                        lookup_terms, merge_packs, score_packs, suggest_packs, validate_pack)

ROOT = Path(__file__).resolve().parents[1]


class TestPackData(unittest.TestCase):
    def test_all_six_packs_validate_and_counts(self):
        packs = load_all_packs()
        self.assertEqual(set(packs), set(PACK_IDS))
        report = json.loads((ROOT / "data" / "migration-report.json").read_text(encoding="utf-8"))
        for pid, pack in packs.items():
            self.assertEqual(pack["schema"], "srte-pack/v1")
            self.assertIn("glosses", pack)
            self.assertEqual(len(pack["corrections"]), report["packs"][pid]["corrections"])
            self.assertEqual(len(pack["casing"]), report["packs"][pid]["casing"])
            self.assertEqual(len(pack["glosses"]), report["packs"][pid]["glosses"])
            self.assertGreater(len(pack["glosses"]), 10, pid)
            for note in [v.get("note", "") for v in pack["corrections"].values()]:
                self.assertNotIn("用户确认", note, pid)
        self.assertIn("compact_units", packs["general"])
        self.assertIn("title_aliases", packs["general"])
        self.assertGreaterEqual(len(packs["general"]["titles"]), 100)
        self.assertIn("暗黑4", packs["general"]["title_aliases"])
        self.assertNotIn("暗黑4", packs["general"]["titles"])
        self.assertIn("暗黑破坏神IV", packs["general"]["titles"])
        self.assertIn("Maya", packs["dcc-3d"]["glosses"])
        report = json.loads((ROOT / "data" / "migration-report.json").read_text(encoding="utf-8"))
        self.assertGreater(report["dropped_cjk_to_latin_count"], 0)
        for pid, pack in packs.items():
            cjk_to_latin = [k for k, v in pack["corrections"].items()
                            if __import__("re").search(r"[\u4e00-\u9fff]", k) and __import__("re").search(r"[A-Za-z]", v["to"])]
            self.assertEqual(cjk_to_latin, [], pid)
            for kw in pack["keywords"]:
                if __import__("re").search(r"[\u4e00-\u9fff]", kw):
                    self.assertGreaterEqual(len(kw.strip()), 2, kw)

    def test_sample_personal_glossary_valid(self):
        from srte.config import validate_glossary
        data = json.loads((ROOT / "examples" / "sample-personal-glossary.json").read_text(encoding="utf-8"))
        validated = validate_glossary(data)
        self.assertGreater(len(validated["terms"]), 100)
        report = json.loads((ROOT / "data" / "migration-report.json").read_text(encoding="utf-8"))
        self.assertGreater(report["historical_user_rows"], 100)

    def test_validation_rejects_bad_pack(self):
        pack = load_pack("general")
        bad = json.loads(json.dumps(pack))
        bad["glosses"]["Term"] = "no chinese"
        with self.assertRaises(PackError):
            validate_pack(bad)
        bad2 = json.loads(json.dumps(pack))
        bad2["corrections"]["x"] = {"to": "x"}
        with self.assertRaises(PackError):
            validate_pack(bad2)
        bad3 = json.loads(json.dumps(pack))
        bad3["corrections"]["概念设计"] = {"to": "Concept Design", "note": ""}
        with self.assertRaises(PackError):
            validate_pack(bad3)
        bad4 = json.loads(json.dumps(pack))
        bad4["keywords"] = ["类"]
        with self.assertRaises(PackError):
            validate_pack(bad4)

    def test_multi_pack_no_cap_and_conflicts(self):
        classes = load_all_packs()
        bundle = merge_packs(["general", "dcc-3d", "programming", "texturing"], classes)
        self.assertEqual(len(bundle.selected), 4)
        # simulated conflict through direct merge of modified packs
        a = json.loads(json.dumps(classes["dcc-3d"])); b = json.loads(json.dumps(classes["programming"]))
        a["corrections"]["samekey"] = {"to": "Alpha", "note": ""}
        b["corrections"]["samekey"] = {"to": "Beta", "note": ""}
        classes2 = dict(classes, **{"dcc-3d": a, "programming": b})
        bundle2 = merge_packs(["dcc-3d", "programming"], classes2)
        self.assertTrue(any(c["key"] == "samekey" for c in bundle2.conflicts))
        self.assertNotIn("samekey", bundle2.corrections)


class TestLookupAndScoring(unittest.TestCase):
    def test_lookup_statuses(self):
        bundle = merge_packs(["general", "realtime-game", "ai-generation"], load_all_packs())
        res = lookup_terms(["Owatch", "Rookies Award", "TypeNode", "Rodin"], bundle)
        self.assertEqual(res[0]["status"], "asr_match")
        self.assertEqual(res[0]["resolved"], "Overwatch")
        self.assertEqual(res[1]["status"], "known_correct")
        self.assertEqual(res[2]["status"], "unmatched")
        self.assertTrue(any(x["correct"] == "TypeNow" for x in res[2].get("contextual_matches", [])))
        self.assertEqual(res[3]["status"], "unmatched")

    def test_lookup_gloss_and_rejected(self):
        bundle = merge_packs(["general", "dcc-3d"], load_all_packs())
        res = lookup_terms(["Maya"], bundle)[0]
        self.assertEqual(res["gloss"]["zh"], "三维动画软件")
        glo = {"schema": "srte-glossary/v1", "terms": {}, "glosses": {"Maya": "三维软件"}, "casing": {}, "rejected": []}
        applied = apply_glossary(bundle, glo)
        self.assertEqual(lookup_terms(["Maya"], applied)[0]["gloss"]["zh"], "三维软件")

    def test_scoring_boundaries(self):
        packs = load_all_packs()
        self.assertGreater(score_packs(["UE5 material"], packs)["realtime-game"], 0)
        self.assertEqual(score_packs(["value, issue, true"], packs)["realtime-game"], 0)
        scores = score_packs(["typenow"], packs)
        self.assertGreater(scores["ai-generation"], 0)
        self.assertIn("ai-generation", suggest_packs(scores))


if __name__ == "__main__":
    unittest.main()

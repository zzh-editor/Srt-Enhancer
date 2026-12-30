import _bootstrap  # noqa: F401
import json
import re
import unittest
from pathlib import Path

from srte.cli import build_parser

ROOT = Path(__file__).resolve().parents[1]


class TestSkillContract(unittest.TestCase):
    def test_skill_md_under_500_chars_and_frontmatter(self):
        content = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(content), 500, f"SKILL.md has {len(content)} chars")
        m = re.match(r"^---\n(.*?)\n---\n", content, re.S)
        self.assertIsNotNone(m)
        front = m.group(1)
        self.assertIn("name: srt-enhancer", front)
        desc = next(l for l in front.splitlines() if l.startswith("description:"))
        for term in ("SRT", "优化", "校正", "合并", "断句", "不用于", "转录", "翻译", "竖屏"):
            self.assertIn(term, desc)

    def test_referenced_files_exist(self):
        for f in ("SKILL.md", "README.md", "LICENSE"):
            self.assertTrue((ROOT / f).exists(), f)
        for path in ["references/workflow.md", "references/review.md", "references/configuration.md",
                     "references/data-packs.md", "references/editing-rules.md", "references/integration.md",
                     "data/migration-report.json", "examples/sample-personal-glossary.json"]:
            self.assertTrue((ROOT / path).exists(), path)
        for ref in ROOT.joinpath("references").glob("*.md"):
            for link in re.findall(r"`([a-z-]+\.md)`", ref.read_text(encoding="utf-8")):
                self.assertTrue((ref.parent / link).exists(), f"{ref.name} -> {link}")

    def test_trigger_prompts(self):
        p = json.loads((ROOT / "tests" / "trigger_prompts.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(p["positive"]), 5)
        self.assertGreaterEqual(len(p["negative"]), 5)
        self.assertTrue(any("合并" in x and "断句" in x for x in p["positive"]))
        self.assertTrue(any("转录" in x for x in p["negative"]))
        self.assertTrue(any("翻译" in x for x in p["negative"]))
        self.assertTrue(any("竖屏" in x for x in p["negative"]))

    def test_no_third_party_and_single_entry(self):
        allowed = {"__future__", "argparse", "base64", "dataclasses", "datetime", "difflib", "hashlib",
                   "json", "os", "pathlib", "re", "sys", "tempfile", "traceback", "unicodedata"}
        scripts = list((ROOT / "scripts").rglob("*.py"))
        self.assertTrue(scripts)
        for s in scripts:
            text = s.read_text(encoding="utf-8")
            for mod in re.findall(r"^(?:from|import)\s+([A-Za-z_][A-Za-z0-9_]*)", text, re.M):
                if mod == "srte":
                    continue
                self.assertIn(mod, allowed, f"{s.name} imports {mod}")
        top = {p.name for p in (ROOT / "scripts").glob("*.py")}
        self.assertEqual(top, {"srt_enhancer.py"})
        self.assertFalse((ROOT / "scripts" / "srte" / "vertical.py").exists())

    def test_docs_flags_match_parser(self):
        parser = build_parser()
        flags = set()
        def collect(p, seen=None):
            seen = seen or set()
            if id(p) in seen:
                return
            seen.add(id(p))
            for action in p._actions:
                for opt in action.option_strings:
                    if opt.startswith("--"):
                        flags.add(opt)
                if hasattr(action, "choices") and isinstance(action.choices, dict):
                    for sub in action.choices.values():
                        collect(sub, seen)
        collect(parser)
        docs = [ROOT / "SKILL.md"] + list((ROOT / "references").glob("*.md"))
        for doc in docs:
            text = doc.read_text(encoding="utf-8")
            for flag in set(re.findall(r"--[a-z][a-z0-9-]+", text)):
                self.assertIn(flag, flags, f"{doc.name} documents unknown flag {flag}")


class TestGoldenData(unittest.TestCase):
    def test_golden_fixtures_exist(self):
        fixtures = sorted((ROOT / "tests" / "fixtures").glob("*.srt"))
        self.assertGreaterEqual(len(fixtures), 2)
        self.assertTrue((ROOT / "tests" / "test_golden.py").exists())


if __name__ == "__main__":
    unittest.main()

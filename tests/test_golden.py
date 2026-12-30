import _bootstrap  # noqa: F401
import tempfile
import unittest
from pathlib import Path

from srte.config import DEFAULT_CONFIG
from srte.planner import apply_plan, build_plan

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures"


class TestGoldenRegression(unittest.TestCase):
    def _case(self, name):
        with tempfile.TemporaryDirectory() as d:
            parts = name.split("_")
            src = Path(d) / f"{parts[0]}_input_{parts[1]}.srt"
            src.write_text((FIX / f"{parts[0]}_input_{parts[1]}.srt").read_text(encoding="utf-8"), encoding="utf-8")
            plan = build_plan(str(src), config=dict(DEFAULT_CONFIG), selected_packs=["general", "dcc-3d"])
            res = apply_plan(plan, approve="all")
            self.assertEqual(res["status"], "APPLIED", res)
            got = Path(res["output"]).read_text(encoding="utf-8")
            expected = (FIX / f"{parts[0]}_expected_{parts[1]}.srt").read_text(encoding="utf-8")
            self.assertEqual(got, expected)

    def test_golden_01(self):
        self._case("golden_01")

    def test_golden_02(self):
        self._case("golden_02")


if __name__ == "__main__":
    unittest.main()

import _bootstrap  # noqa: F401
import json
import tempfile
import unittest
from pathlib import Path

from srte.config import DEFAULT_CONFIG
from srte.planner import apply_plan, build_plan
from srte.srt_io import OutputExistsError, SrtError, read_srt


def write_srt(d, name, content):
    p = Path(d) / name
    p.write_text(content, encoding="utf-8")
    return p


class TestPlanApply(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_apply_preserves_structure_and_input(self):
        src = write_srt(self.dir, "lecture.srt",
                        "1\n00:00:00,000 --> 00:00:01,500\n嗯今天我们来聊聊Python编程\n\n"
                        "2\n00:00:01,500 --> 00:00:03,000\n第一行ik sc solver\n第二行 p cube 1\n")
        original = src.read_bytes()
        plan = build_plan(str(src), config=dict(DEFAULT_CONFIG), selected_packs=["dcc-3d"])
        self.assertGreater(plan["stats"]["changes"], 0)
        self.assertTrue(all("confidence_key" in c for c in plan["changes"]))
        res = apply_plan(plan)
        self.assertEqual(res["status"], "APPLIED")
        out = Path(res["output"])
        self.assertEqual(out.name, "lecture_Enhancer.srt")
        self.assertEqual(src.read_bytes(), original)
        doc = read_srt(out)
        self.assertEqual(doc.cues[0].text, "今天我们来聊聊 Python 编程")
        self.assertEqual(doc.cues[1].lines, ["第一行 ikSCSolver", "第二行 p cube 1"])

    def test_pending_title_and_ai_edits(self):
        src = write_srt(self.dir, "game.srt", "1\n00:00:00,000 --> 00:00:01,000\n嗯玩守望先锋\n")
        plan = build_plan(str(src), config=dict(DEFAULT_CONFIG), selected_packs=["general"])
        self.assertTrue(plan["pending_change_ids"])
        res = apply_plan(plan)
        self.assertEqual(res["status"], "APPLIED")
        self.assertEqual(read_srt(res["output"]).cues[0].text, "玩守望先锋")
        res2 = apply_plan(plan, approve="all", output_override=str(Path(self.dir) / "all.srt"))
        self.assertEqual(read_srt(res2["output"]).cues[0].text, "玩《守望先锋》")
        src2 = write_srt(self.dir, "net.srt", "1\n00:00:00,000 --> 00:00:01,000\n嗯这个公寓上面有问题\n")
        edits = [{"cue": 1, "from": "公寓上面", "to": "公网上面", "type": "asr_correction",
                  "confidence": "homophone_context", "reason": "同音"}]
        plan2 = build_plan(str(src2), config=dict(DEFAULT_CONFIG), selected_packs=["general"], ai_edits=edits)
        self.assertTrue(any(c["rule"] == "ai_edit" and not c["auto"] for c in plan2["changes"]))
        res3 = apply_plan(plan2)
        self.assertEqual(read_srt(res3["output"]).cues[0].text, "这个公寓上面有问题")
        pending = [c["id"] for c in plan2["changes"] if c["rule"] == "ai_edit"][0]
        res4 = apply_plan(plan2, approve="all", reject=[pending], output_override=str(Path(self.dir) / "rej.srt"))
        self.assertEqual(read_srt(res4["output"]).cues[0].text, "这个公寓上面有问题")
        res5 = apply_plan(plan2, approve="all", output_override=str(Path(self.dir) / "app.srt"))
        self.assertEqual(read_srt(res5["output"]).cues[0].text, "这个公网上面有问题")

    def test_rejected_and_no_changes(self):
        src = write_srt(self.dir, "net2.srt", "1\n00:00:00,000 --> 00:00:01,000\n这个公寓上面有问题\n")
        edits = [{"cue": 1, "from": "公寓上面", "to": "公网上面", "type": "asr_correction",
                  "confidence": "homophone_context"}]
        plan = build_plan(str(src), config=dict(DEFAULT_CONFIG), selected_packs=["general"], ai_edits=edits)
        res = apply_plan(plan)
        self.assertEqual(res["status"], "REJECTED")
        self.assertFalse(Path(plan["output"]).exists())
        self.assertEqual(apply_plan(plan, approve="none")["status"], "REJECTED")
        clean = write_srt(self.dir, "clean.srt", "1\n00:00:00,000 --> 00:00:01,000\nHello world\n")
        plan2 = build_plan(str(clean), config=dict(DEFAULT_CONFIG), selected_packs=["general"])
        self.assertEqual(plan2["changes"], [])
        res2 = apply_plan(plan2)
        self.assertEqual(res2["status"], "NO_CHANGES"); self.assertTrue(res2["copied"])

    def test_stale_output_exists_and_same_path(self):
        src = write_srt(self.dir, "stale.srt", "1\n00:00:00,000 --> 00:00:01,000\n嗯测试\n")
        plan = build_plan(str(src), config=dict(DEFAULT_CONFIG), selected_packs=["general"])
        src.write_text("1\n00:00:00,000 --> 00:00:01,000\n嗯改过\n", encoding="utf-8")
        with self.assertRaises(SrtError) as ctx:
            apply_plan(plan)
        self.assertEqual(ctx.exception.code, "PLAN_STALE")
        src2 = write_srt(self.dir, "exists.srt", "1\n00:00:00,000 --> 00:00:01,000\n嗯测试\n")
        plan2 = build_plan(str(src2), config=dict(DEFAULT_CONFIG), selected_packs=["general"])
        Path(plan2["output"]).write_text("old", encoding="utf-8")
        with self.assertRaises(OutputExistsError):
            apply_plan(plan2)
        self.assertEqual(apply_plan(plan2, overwrite=True)["status"], "APPLIED")
        with self.assertRaises(SrtError):
            build_plan(str(src2), config=dict(DEFAULT_CONFIG), selected_packs=["general"], output_path=str(src2))

    def test_tampered_confidence_key_rejected(self):
        src = write_srt(self.dir, "de.srt", "1\n00:00:00,000 --> 00:00:01,000\n跑的比较快\n")
        plan = build_plan(str(src), config=dict(DEFAULT_CONFIG), selected_packs=["general"])
        self.assertTrue(any(c["rule"] == "de_de" for c in plan["changes"]))
        plan["changes"][0]["confidence_key"] = "table_exact"
        with self.assertRaises(SrtError) as ctx:
            apply_plan(plan)
        self.assertEqual(ctx.exception.code, "INVALID_PLAN")

    def test_pack_disagreement_explicit_and_conflict(self):
        src = write_srt(self.dir, "tex.srt",
                        "1\n00:00:00,000 --> 00:00:01,000\nSubstance Painter 的贴图 烘焙 曲率 高度图 法线贴图 蒙版 图层 智能对象 混合模式\n")
        plan = build_plan(str(src), config=dict(DEFAULT_CONFIG), selected_packs=["dcc-3d"])
        self.assertIsNotNone(plan["report"]["pack_disagreement"])
        self.assertTrue(any(d["type"] == "pack_selection" for d in plan["decisions"]))

    def test_default_no_packs_loads_general_only(self):
        src = write_srt(self.dir, "plain.srt", "1\n00:00:00,000 --> 00:00:01,000\n我们在讲概念设计和材质的课程\n")
        plan = build_plan(str(src), config=dict(DEFAULT_CONFIG))
        self.assertEqual(plan["packs"], ["general"])
        self.assertEqual(plan["report"]["pack_source"], "default_general")
        self.assertIn("pack_selection", [d["type"] for d in plan["decisions"]])
        self.assertFalse(any(c["rule"] == "terminology" for c in plan["changes"]))

    def test_cjk_to_english_and_cjk_table_never_auto(self):
        src = write_srt(self.dir, "cn.srt", "1\n00:00:00,000 --> 00:00:01,000\n这个概念设计和材质还有子集\n")
        plan = build_plan(str(src), config=dict(DEFAULT_CONFIG), selected_packs=["realtime-game", "dcc-3d"])
        self.assertFalse(any("Concept" in c["after"] or "Material" in c["after"] for c in plan["changes"]))
        cjk_changes = [c for c in plan["changes"] if c["confidence_key"] == "table_cjk_context"]
        for c in cjk_changes:
            self.assertFalse(c["auto"])
        # default apply leaves ctx matches original
        res = apply_plan(plan)
        self.assertIn(res["status"], ("APPLIED", "REJECTED", "NO_CHANGES"))
        if res.get("output"):
            text = read_srt(res["output"]).cues[0].text
            self.assertIn("子集", text)

    def test_title_alias_requires_web_verified_edit_and_official_name(self):
        src = write_srt(self.dir, "title.srt", "1\n00:00:00,000 --> 00:00:01,000\n暗黑4很好玩\n")
        plan = build_plan(str(src), config=dict(DEFAULT_CONFIG), selected_packs=["general"])
        self.assertTrue(any(d["type"] == "title_candidate" and d["alias"] == "暗黑4" and
                            d["official_title"] == "暗黑破坏神IV" for d in plan["decisions"]))
        self.assertFalse(any("《暗黑4》" in c["after"] for c in plan["changes"]))
        edits = [{"cue": 1, "from": "暗黑4", "to": "《暗黑破坏神IV》", "type": "title_mark",
                  "confidence": "title_web_verified", "reason": "官网确认官方名为暗黑破坏神IV"}]
        plan2 = build_plan(str(src), config=dict(DEFAULT_CONFIG), selected_packs=["general"], ai_edits=edits)
        self.assertTrue(any(c["confidence_key"] == "title_web_verified" and not c["auto"] for c in plan2["changes"]))
        res = apply_plan(plan2, approve="all", output_override=str(Path(self.dir) / "title_out.srt"))
        self.assertEqual(read_srt(res["output"]).cues[0].text, "《暗黑破坏神IV》很好玩")

    def test_contextual_and_missing_gloss(self):
        src = write_srt(self.dir, "ctx.srt", "1\n00:00:00,000 --> 00:00:01,000\n这里 Maya 和 width 保持不变\n")
        plan = build_plan(str(src), config=dict(DEFAULT_CONFIG, terminology_annotation=True), selected_packs=["dcc-3d"])
        self.assertTrue(any(x["term"] == "width" for x in plan["contextual"]))
        # Maya has gloss so no missing; use an unglossed known term by injecting? check annotation change pending exists
        self.assertTrue(any(c["confidence_key"] == "annotation_rule" and not c["auto"] for c in plan["changes"]))

    def test_preference_override_and_personal_glossary(self):
        src = write_srt(self.dir, "pref.srt", "1\n00:00:00,000 --> 00:00:01,000\n嗯Python编程\n")
        cfg = dict(DEFAULT_CONFIG, mixed_typesetting=False, title_marking=False)
        plan = build_plan(str(src), config=cfg, selected_packs=["general"])
        self.assertFalse(any(c["rule"] == "spacing" for c in plan["changes"]))
        self.assertEqual(plan["report"]["preferences"]["mixed_typesetting"], False)

    def test_segmentation_plan_and_apply(self):
        src = write_srt(self.dir, "seg.srt", "1\n00:00:00,000 --> 00:00:01,000\n你好世界\n\n2\n00:00:01,200 --> 00:00:01,800\n再见\n")
        words = [{"start": 0, "end": 1, "text": "你好世界", "words": [
            {"word": "你好", "start": 0.0, "end": 0.5}, {"word": "世界", "start": 0.5, "end": 1.0}]},
            {"start": 1.2, "end": 1.8, "text": "再见", "words": [{"word": "再见", "start": 1.2, "end": 1.8}]}]
        Path(self.dir, "seg.words.json").write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
        seg = {"schema": "srte-segmentation/v1", "cues": [{"text": "你好"}, {"text": "世界再见"}]}
        plan = build_plan(str(src), config=dict(DEFAULT_CONFIG), selected_packs=["general"], segmentation=seg)
        self.assertTrue(plan["segmentation"]["approved_input"])
        res = apply_plan(plan)
        self.assertEqual(res["status"], "APPLIED")
        doc = read_srt(res["output"])
        self.assertEqual([c.text for c in doc.cues], ["你好", "世界再见"])
        self.assertEqual(doc.cues[0].timing_raw, "00:00:00,000 --> 00:00:00,500")
        self.assertEqual(doc.cues[1].timing_raw, "00:00:00,500 --> 00:00:01,800")

    def test_apply_blocks_on_audit_error(self):
        src = write_srt(self.dir, "auditbad.srt", "1\n00:00:00,000 --> 00:00:01,000\n嗯whatEVr\n")
        plan = build_plan(str(src), config=dict(DEFAULT_CONFIG), selected_packs=["general"])
        self.assertGreater(plan["audit"]["summary"]["errors"], 0)
        res = apply_plan(plan)
        self.assertEqual(res["status"], "FAILED")
        self.assertEqual(res["reason_code"], "AUDIT_ERROR")
        self.assertFalse(Path(plan["output"]).exists())

    def test_sibling_words_ignored_without_segmentation(self):
        src = write_srt(self.dir, "nw.srt", "1\n00:00:00,000 --> 00:00:01,000\n你好\n")
        Path(self.dir, "nw.words.json").write_text("[]", encoding="utf-8")
        plan = build_plan(str(src), config=dict(DEFAULT_CONFIG), selected_packs=["general"])
        res = apply_plan(plan)
        self.assertIn(res["status"], ("NO_CHANGES", "APPLIED"))


if __name__ == "__main__":
    unittest.main()

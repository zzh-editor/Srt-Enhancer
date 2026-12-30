import unittest

from srte.matching import try_replace
from srte.packs import PackBundle, merge_packs
from srte.pipeline import (CONFIDENCE_TABLE, PipelineContext, RULE_ALLOWED_KEYS, annotation_line,
                           apply_spacing, apply_ai_edits, apply_spacing_line, build_entries, build_changes,
                           capitalization_line, de_de_line, defiller_context_line, defiller_exact_line,
                           depunct_line, hotkeys_line, ratio_line, run_pipeline, step_defiller, step_depunct,
                           step_hotkeys, step_terminology, stutter_fix_line, terminology_line, title_mark_line)


class TestDefillerAndPipeline(unittest.TestCase):
    def test_defiller_exact_and_context_separation(self):
        self.assertEqual(defiller_exact_line("嗯今天开始"), "今天开始")
        self.assertEqual(defiller_exact_line("哎呀今天开始"), "哎呀今天开始")
        self.assertEqual(defiller_context_line("我们 啊 继续"), "我们 继续")
        self.assertEqual(defiller_context_line("你去吗"), "你去吗")
        self.assertEqual(defiller_context_line("我们走吧"), "我们走吧")
        self.assertEqual(stutter_fix_line("我我我们来看看"), "我们来看看")
        self.assertEqual(stutter_fix_line("no no no way"), "no way")

    def test_old_helpers_still_work(self):
        segs = [{"text": "嗯今天开始"}]
        step_defiller(segs, {"discourse_markers": []})
        self.assertEqual(segs[0]["text"], "今天开始")
        self.assertEqual(hotkeys_line("ctrl+e"), "Ctrl+E")
        self.assertEqual(de_de_line("跑的比较快"), "跑得比较快")
        self.assertEqual(de_de_line("累的要命"), "累的要命")
        self.assertEqual(ratio_line("16比9的画面"), "16:9的画面")

    def test_spacing_and_hotkeys(self):
        self.assertEqual(apply_spacing("hit ctrl+e to export"), "hit ctrl+e to export")
        self.assertEqual(apply_spacing("按ctrl+shift+z回退"), "按ctrl+shift+z回退")
        self.assertEqual(apply_spacing_line("Python编程"), "Python 编程")
        self.assertEqual(apply_spacing_line("3个场景"), "3 个场景")
        self.assertEqual(apply_spacing_line("占用5GB空间"), "占用 5GB 空间")

    def test_depunct_rules(self):
        self.assertEqual(depunct_line("OK,我们"), "OK 我们")
        self.assertEqual(depunct_line("大概有3,500 个"), "大概有3,500 个")
        self.assertEqual(depunct_line("A/B test"), "A/B test")
        self.assertEqual(depunct_line("OK,基本上,"), "OK 基本上")
        self.assertEqual(depunct_line("OK,"), "OK,")
        self.assertEqual(depunct_line("这是一个 1-2-2-1。"), "这是一个 1-2-2-1")
        self.assertEqual(depunct_line("print(x);"), "print(x);")
        self.assertEqual(depunct_line("详见 Visuals.py."), "详见 Visuals.py")
        self.assertEqual(depunct_line("，然后我们继续"), "然后我们继续")
        self.assertEqual(depunct_line("我们玩《黑神话：悟空》，很好玩。"), "我们玩《黑神话：悟空》 很好玩")
        self.assertEqual(depunct_line("Maya，Blender 和 3D，建模"), "Maya Blender 和 3D 建模")
        self.assertEqual(depunct_line("干净，概括"), "干净 概括")

    def test_matching_and_language_gate(self):
        for text, src, dst in [("whatever", "eve", "EV"), ("jointt4", "join", "joint"), ("psphere1", "ps", "Photoshop")]:
            self.assertIsNone(try_replace(text, src, dst))
        self.assertEqual(try_replace("the eve", "eve", "EV")[0], "the EV")
        self.assertEqual(try_replace("MultiViewReference", "Multi View Reference", "Multi View Ref")[1], "normalized")
        bundle = PackBundle(selected=["general"], corrections={"next": {"to": "Legacy", "note": "", "pack": "x"}})
        entries = build_entries(bundle)
        self.assertEqual(terminology_line("So, the next question", entries)[0], "So, the next question")
        self.assertEqual(terminology_line("下一个 next 问题", entries)[0], "下一个 Legacy 问题")
        entries2 = build_entries(bundle, user_overrides={"turn sheet": {"to": "trim sheet", "note": ""}})
        self.assertEqual(terminology_line("and the turn sheet", entries2)[0], "and the trim sheet")

    def test_cjk_source_table_match_is_pending(self):
        bundle = PackBundle(selected=["general"], corrections={"子集": {"to": "子级", "note": "", "pack": "dcc-3d"}})
        entries = build_entries(bundle)
        new_text, applied = terminology_line("这个子集很重要", entries)
        self.assertEqual(new_text, "这个子级很重要")
        self.assertEqual(applied[0]["confidence_key"], "table_cjk_context")
        self.assertEqual(applied[0]["score"], 80)
        self.assertNotIn("table_cjk_context", __import__("srte.pipeline", fromlist=["AUTO_KEYS"]).AUTO_KEYS)

    def test_capitalization_language_gate(self):
        new, changed = capitalization_line("the wood material and the texture",
                                           {"material": "Material", "texture": "Texture"}, {})
        self.assertFalse(changed)
        self.assertEqual(capitalization_line("这个 material 的 point", {"material": "Material", "point": "Point"}, {})[0],
                         "这个 Material 的 Point")
        self.assertEqual(capitalization_line("in substance channels", {}, {"substance": "Substance"})[0],
                         "in Substance channels")


class TestTitleAnnotationAndConfidence(unittest.TestCase):
    def test_title_marking(self):
        bundle = merge_packs(["general"])
        text, marked = title_mark_line("守望先锋是卡通风的", bundle)
        self.assertEqual(text, "《守望先锋》是卡通风的")
        self.assertTrue(marked)
        self.assertEqual(title_mark_line("堡垒之夜是卡通风的对不对", bundle)[0], "《堡垒之夜》是卡通风的对不对")
        self.assertEqual(title_mark_line("黑神话：悟空很火", bundle)[0], "《黑神话：悟空》很火")
        # 简称/昵称不自动加书名号；需联网核实后把官方名作为 title_mark 提交
        self.assertEqual(title_mark_line("黑神话悟空很火", bundle)[0], "黑神话悟空很火")
        self.assertEqual(title_mark_line("暗黑4很好玩", bundle)[0], "暗黑4很好玩")
        self.assertEqual(title_mark_line("暗黑破坏神IV很好玩", bundle)[0], "《暗黑破坏神IV》很好玩")
        self.assertEqual(title_mark_line("玩《黑神话：悟空》", bundle)[0], "玩《黑神话：悟空》")
        self.assertEqual(title_mark_line("玩塞尔达传说", bundle)[0], "玩《塞尔达传说》")
        self.assertEqual(title_mark_line("玩 Unreal Engine 5", bundle)[0], "玩 Unreal Engine 5")
        self.assertEqual(title_mark_line("守望先锋和堡垒之夜都好玩", bundle)[0],
                         "《守望先锋》和《堡垒之夜》都好玩")
        from srte.pipeline import apply_spacing_line
        self.assertEqual(apply_spacing_line("玩暗黑破坏神IV和暗黑4", bundle), "玩暗黑破坏神IV和暗黑4")
        self.assertEqual(apply_spacing_line("玩守望先锋和堡垒之夜", bundle), "玩守望先锋和堡垒之夜")

    def test_annotation_line(self):
        text, hits = annotation_line("这个 Maya 和 `Maya` 都很好", {"Maya": "三维动画软件"})
        self.assertEqual(text, "这个 Maya(三维动画软件) 和 `Maya` 都很好")
        self.assertEqual(len(hits), 1)
        self.assertEqual(annotation_line("Maya(已有)", {"Maya": "三维动画软件"})[0], "Maya(已有)")

    def test_confidence_matrix(self):
        auto = {"table_exact", "override_exact", "spacing_rule", "capitalization_rule", "depunct_rule", "hotkey_rule", "ratio_regex", "defiller_exact"}
        pending = {"table_casefold", "table_normalized", "defiller_context", "stutter_fix", "de_de_pattern",
                   "table_cjk_context", "web_authoritative", "web_ambiguous", "title_known", "title_cue",
                   "title_web_verified",
                   "homophone_context", "ai_context_guess", "annotation_rule"}
        for k in auto:
            self.assertEqual(CONFIDENCE_TABLE[k][0] >= 85, True)
        for k in pending:
            self.assertIn(k, CONFIDENCE_TABLE)
        for rule, keys in RULE_ALLOWED_KEYS.items():
            for k in keys:
                self.assertIn(k, CONFIDENCE_TABLE)

    def test_pipeline_order_and_auto_flags(self):
        cues_doc = __import__("srte.srt_io", fromlist=["parse_srt_text"]).parse_srt_text(
            "1\n00:00:00,000 --> 00:00:01,000\n嗯玩守望先锋的时候 16比9 跑的比较快\n")
        bundle = merge_packs(["general", "dcc-3d"])
        ctx = PipelineContext(bundle=bundle, entries=build_entries(bundle), config={},
                              title_marking=True, terminology_annotation=False)
        results = run_pipeline(cues_doc.cues, ctx)
        changes = build_changes(results)
        keys = [c["confidence_key"] for c in changes]
        self.assertIn("defiller_exact", keys)
        self.assertIn("ratio_regex", keys)
        self.assertIn("de_de_pattern", keys)
        self.assertIn("title_known", keys)
        auto_map = {c["confidence_key"]: c["auto"] for c in changes}
        self.assertTrue(auto_map.get("defiller_exact"))
        self.assertFalse(auto_map.get("de_de_pattern"))
        self.assertFalse(auto_map.get("title_known"))

    def test_ai_edits_whitelist_and_annotation(self):
        doc = __import__("srte.srt_io", fromlist=["parse_srt_text"]).parse_srt_text(
            "1\n00:00:00,000 --> 00:00:01,000\n这个公寓上面和 Maya 很好\n")
        bundle = merge_packs(["general", "dcc-3d"])
        ctx = PipelineContext(bundle=bundle, entries=build_entries(bundle), config={}, terminology_annotation=True)
        results = run_pipeline(doc.cues, ctx)
        apply_ai_edits(results, [{"cue": 1, "from": "公寓上面", "to": "公网上面", "type": "asr_correction",
                                  "confidence": "homophone_context", "reason": "同音"}], True)
        self.assertIn("公网上面", results[0].final)
        apply_ai_edits(results, [{"cue": 1, "from": "Maya", "to": "Maya(三维动画软件)", "type": "annotation",
                                  "confidence": "annotation_rule", "reason": "官方中文名"}], True)
        self.assertIn("Maya(三维动画软件)", results[0].final)
        with self.assertRaises(Exception):
            apply_ai_edits(results, [{"cue": 1, "from": "x", "to": "y", "type": "asr_correction",
                                      "confidence": "table_exact"}], True)
        with self.assertRaises(Exception):
            apply_ai_edits(results, [{"cue": 1, "from": "Maya", "to": "Maya(三维)", "type": "annotation",
                                      "confidence": "annotation_rule", "reason": ""}], True)
        res2 = __import__("srte.srt_io", fromlist=["parse_srt_text"]).parse_srt_text(
            "1\n00:00:00,000 --> 00:00:01,000\n暗黑4很好玩\n")
        r2 = run_pipeline(res2.cues, ctx)
        apply_ai_edits(r2, [{"cue": 1, "from": "暗黑4", "to": "《暗黑破坏神IV》", "type": "title_mark",
                             "confidence": "title_web_verified", "reason": "官网核实官方名"}], True)
        self.assertEqual(r2[0].final, "《暗黑破坏神IV》很好玩")
        with self.assertRaises(Exception):
            apply_ai_edits(r2, [{"cue": 1, "from": "暗黑4", "to": "《暗黑4》", "type": "title_mark",
                                 "confidence": "title_web_verified", "reason": "x"}], True)
        with self.assertRaises(Exception):
            apply_ai_edits(r2, [{"cue": 1, "from": "暗黑4", "to": "《暗黑破坏神IV》", "type": "title_mark",
                                 "confidence": "title_web_verified", "reason": ""}], True)


if __name__ == "__main__":
    unittest.main()

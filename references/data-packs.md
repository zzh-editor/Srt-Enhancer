# 数据包、释义与查词

6 个包：`general`（通用，始终加载；大小写、文件格式、快捷键、作品名、混排复合词与单位、中文释义）、`dcc-3d`（Maya/Blender/Houdini/ZBrush/Rigging）、`realtime-game`（Unreal/游戏行业）、`texturing`（Substance/Photoshop）、`ai-generation`（AI 3D/生成工具）、`programming`（Python/编程工具）。每次只加载通用包、AI 选中的领域包（数量不限）与个人库，不做全表匹配。

包 schema `srte-pack/v1`：`schema`、`id`、`name`、`keywords`、`search_context`、`corrections`（`asr→{to,note}`）、`casing`（小写→标准）、`known_correct`、`contextual`（`asr→[{to,note}]`）、`glosses`（英文术语→中文释义）；`general` 另含 `compounds`、`compound_fixups`、`compact_units`、`titles`（官方作品名）、`title_aliases`（简称/非官方写法 → 候选官方名，只提示不自动标）、`game_cues`、`film_cues`、`title_tool_blacklist`。迁移剪枝记录在 `data/migration-report.json` 的 `pruned_corrections` 与 `dropped_cjk_to_latin`；内置包不再包含明显泛用词、单字中文源词或低价值误识条目。

迁移边界：内置包只收录原 1.0.1 词表的编号领域章节（1–12）与大小写校准表；所有“用户确认修正/用户确认持久化”历史行移入 `examples/sample-personal-glossary.json`，默认不加载。`data/migration-report.json` 记录逐包修正数、大小写数、上下文条目数、已知正确词数、释义数、关键词数与历史行数；测试校验包结构与计数一致、内置包无“用户确认”说明。

选包与冲突：`plan` 总是对抽样字幕做关键词打分并记入 `report.pack_scores`、`matched_keywords`。未传 `--packs` 时只加载 `general`（`source=default_general`），只输出建议与 `decisions.pack_selection`，不自动加载领域包；显式 `--packs` 才按显式集合加载（`source=explicit`），若与打分建议不一致写入 `report.pack_disagreement`，不改变加载，改包须重新 `plan`。单字符 CJK 关键词禁止进入关键词表。同 key 冲突（目标/大小写/释义不同）不静默覆盖，列入 `report.pack_conflicts` 与 `decisions`，该 key 不自动替换。

术语安全：内置包的 `corrections` 禁止“CJK 源词 → 含 ASCII 字母目标”（`validate_pack` 拒绝加载）；迁移时这类历史条目清理并记入 `data/migration-report.json` 的 `dropped_cjk_to_latin`。CJK 源词的包内匹配即使精确也按 `table_cjk_context`（80，待拍板）处理，不自动替换；只有显式 `--overrides`/个人库确认项可按用户覆盖生效。

查词：`lookup` 支持候选位置参数、`--terms-json`、`--terms-base64`、`--terms-file`，返回 `asr_match`/`known_correct`/`unmatched`、`matches`、`resolved`、`contextual_matches`、可选 `gloss`，并返回所选包的 `search_context`。只对 `unmatched` 联网查词（只发词与必要上下文），确认权威写法才通过 `--web-overrides` 进入计划（待拍板）。

术语括注：只在 `terminology_annotation=true` 时运行，只对英文行业术语追加 `(<中文释义>)`，不括日常词；跳过代码/公式/路径/已有括号；任意语言的条目都可括注。释义来源为所选包 `glosses`、个人库 `glosses` 或 AI 生成并经核实的结果（`--ai-edits` `type:"annotation"`，`annotation_rule`），全部进入待拍板。缺释义的英文术语进入 `missing_gloss` 决策，确认后 `glossary add-gloss TERM ZH --target personal|builtin --pack <id>` 写入再重跑 `plan`。

# 分级审核与改动规则

## 自动通过与待拍板

自动通过由规则来源决定，不按分数阈值；`apply` 校验 `confidence_key` 属于 `rule` 允许集合并重算 `auto`。

| 来源 / confidence_key | 自动 |
|---|---|
| 术语精确匹配 `table_exact`/`override_exact` | 是 |
| 混排空格 `spacing_rule`、大小写 `capitalization_rule`、标点 `depunct_rule`、快捷键 `hotkey_rule`、比例 `ratio_regex` | 是 |
| 精确犹豫声 `defiller_exact`（仅句首/孤立嗯呃噢唔欸哎嘿） | 是 |
| 大小写折叠/归一化模糊匹配 `table_casefold`/`table_normalized`/`override_*` | 否 |
| 中文源词包内匹配 `table_cjk_context`（含同音/领域中文词） | 否（待拍板） |
| 语境语气词/结巴 `defiller_context`/`stutter_fix`、的得地 `de_de_pattern` | 否 |
| 联网查证 `web_authoritative`/`web_ambiguous`、作品名 `title_known`/`title_cue`/`title_web_verified` | 否 |
| 同音/漏字 `homophone_context`、AI 猜测 `ai_context_guess`、术语括注 `annotation_rule` | 否 |

每处改动记录：条目号/位置、改前、改后、规则来源、置信度键、自动标记；所有改动事后给清单。

## 人工流程

1. 展示分段方案（若有）：合并/断句前后文本与时间对照；用户确认后才把 `--segmentation` 传给 `plan`；拒绝则不带该参数重跑。
2. 展示改动清单：高置信汇总；待拍板逐条列出条目号、改前→改后、分数、原因；`contextual` 候选、`title_candidates`、`pack_disagreement`、`pack_conflicts`、`missing_gloss` 一并列出。有问答组件用单选（全部确认/逐条审核/全部拒绝），否则聊天编号选项；回复含糊时重列，不推进。
3. 用户确认后 `apply`：`--approve all` 全部应用；`--approve "id,id"` 高置信+指定项；`--reject "id"` 拒绝；`--approve none` 全部拒绝不写文件。部分拒绝仍为 `APPLIED`（未批准项保留原文）；所有改动都未批准为 `REJECTED`（不写文件）；无改动为 `NO_CHANGES`（写同内容副本）。用户取消不落盘。
4. 个人库写入：展示当前值/目标值，用户确认后才调用真实写入命令（可先 `--dry-run`）。

## AI 修改边界

- 文本改动只做 ASR 错字还原（同音、漏字）、经联网核实的官方作品名标注与经核实的术语括注，不润色、不补信息、不改语序。
- 字幕块合并/断续只调整边界与时间，不改写词语，必须经用户确认后作为 `--segmentation` 输入。
- AI 可生成术语括注，但只限英文行业术语、不括日常词；必须经权威来源、联网或术语表核实并写明理由，全部进入待拍板。缺释义先确认写入个人术语库或内置包。
- 不把静态词表套到纯英文段落（个人库与显式覆盖除外）；不自动给工具/公司名加《》；不删除有意义的语音。
- 作品名：简称/昵称（如“暗黑4”）不自动加《》；`decisions.title_candidate` 给出别名与候选官方名，AI 必须联网核实官网/权威页面官方写法，用 `--ai-edits` `type:"title_mark"`、`confidence:"title_web_verified"` 并写明核实来源提交，例如 `暗黑4 → 《暗黑破坏神IV》`，禁止输出《暗黑4》。未经联网核实不加书名号。
- 反模式：删“然后/也就是说/对吧/好吧”；把 `import` 等代码关键字大写；对字幕反复叠加跑流水线；默认联网查常见词；把摘要写入 SRT。

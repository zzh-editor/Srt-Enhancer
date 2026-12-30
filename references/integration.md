# 通用调用约定（R27）

调用方（如 `video-transcribe`）调用本技能时，入参：输入 SRT 路径（必填）；输出路径（可选，缺省为输入旁 `{原名}_Enhancer.srt`）；可选本次偏好覆盖；可选临时目录；可选词级时间戳 `.words.json`（缺省自动发现同目录同名文件）与已确认的分段方案。未传偏好覆盖时读已存配置且不重复提问；无配置且当前对话可交互时仍按首次使用问一次并保存，只有无交互界面时用默认值并在计划报告标记 `preferences_source=defaults`。

待拍板项仍由 `srt-enhancer` 技能在当前对话用正文 diff 表呈现并收集决定（`question` 只放简短选项）；无交互界面时只应用自动项，待拍板项保留原文，并在结果说明未决数量。调用方不得自行传 `--approve all` 绕过用户审核；只有用户明确确认后才由技能传 `--approve all` 或具体 id。`apply` 是唯一写输出 SRT 的入口。技能创建唯一临时目录并把计划存到 `<scratch>/plan.json`，在成功/拒绝/失败后清理；`PLAN_STALE` 时重新生成计划，不重放。

技能回复末尾固定状态块：

```text
STATUS: APPLIED | NO_CHANGES | REJECTED | INVALID_ARGS | FAILED
OUTPUT_SRT: <绝对路径或 NONE>
DETAIL: <简短原因或改动摘要>
```

CLI 结果 JSON 使用同一状态枚举；错误 JSON 含 `status`（`INVALID_ARGS` 或 `FAILED`）、`reason_code`、`message` 及行号等定位。退出码：0 正常或 `APPLIED`/`NO_CHANGES`/`REJECTED`；1 `AUDIT_ERROR`/审计失败；2 `INVALID_ARGS`（参数、解析、编码、配置、数据包、计划校验）；3 `OUTPUT_EXISTS`/`WRITE_FAILED`/`OUTPUT_DIR_MISSING`；4 `PLAN_STALE`。`NO_CHANGES` 写出与输入等价副本；`REJECTED` 不写文件；未批准项保留原文；部分拒绝但仍有自动项落盘为 `APPLIED`。

## video-transcribe 交接

`video-transcribe` 完成转录并展示结果后询问是否调用 `srt-enhancer` 润色；同意后查宿主已装技能，已装则调用本技能并传入输入 `.srt` 绝对路径与输出路径（缺省为输入旁 `{原名}_Enhancer.srt`），读取上述状态块；相邻 `.words.json` 可用于字幕块合并/语义断句，由本技能自动发现（也可显式传 `--words`）。`APPLIED`/`NO_CHANGES` 指向 `OUTPUT_SRT`；`REJECTED`/`INVALID_ARGS`/`FAILED` 时 `OUTPUT_SRT` 为 `NONE` 且不改动现有字幕或 `.words.json`，向用户报告 `DETAIL`。未安装时给远程仓库链接 https://github.com/zzh-editor/Srt-Enhancer ，不执行 `git clone`。

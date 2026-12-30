# 配置、个人术语库与导出包

## 配置 `srte-config/v1`

字段：`mixed_typesetting`（默认 true）、`terminology_annotation`（默认 false）、`title_marking`（默认 true）、`language`（zh/en/ja/ko）、`match_mode`（exact/auto）。未知字段或错误类型返回 `INVALID_ARGS`。

`plan` 单次覆盖：`--mixed-typesetting on|off`、`--title-marking on|off`、`--terminology-annotation on|off`，不写配置；生效值与来源（default/config/override）在 `plan.report.preferences` 回显。

## 个人术语库 `srte-glossary/v1`

```json
{
  "schema": "srte-glossary/v1",
  "terms": {"误识": {"to": "正确", "note": "来源"}},
  "glosses": {"Term": "中文释义"},
  "casing": {"lower": "Standard"},
  "rejected": [{"from": "误识", "to": "正确"}]
}
```

个人库优先级最高，适用于任何语言段落；内置包术语、大小写、释义只作用于含中文的条目（显式 overrides 与个人库例外）。`glossary` 命令：`show`、`add-term FROM TO [--note]`、`add-gloss TERM ZH [--target personal|builtin --pack <id>]`、`add-casing LOWER STANDARD`、`reject FROM TO`、`unreject FROM TO`、`remove-term/add-gloss/remove-gloss/remove-casing`。写命令支持 `--dry-run` 返回 `before`/`after`，技能必须先向用户展示并确认再写；每次写入后自动写出 `srte-export.json` 并返回路径。

`--target builtin` 在校验后原子更新 `data/packs/<id>.json` 的 `glosses` 并刷新 `data/migration-report.json` 的计数；技能目录只读或校验失败返回 `FAILED` 且不改文件，用户改用个人库。内置包修改可能被技能升级覆盖。

## 作用域与路径

- 显式 `--config`/`--glossary` 或环境变量 `SRT_ENHANCER_CONFIG`/`SRT_ENHANCER_GLOSSARY` 优先。
- 工作区根取 `--workspace-dir`/`SRT_ENHANCER_WORKSPACE_DIR`，否则文件命令取输入文件目录，其他命令取当前目录。
- `--scope workspace|user` 显式决定；否则工作区根存在 `.srt-enhancer/` 时用 workspace，否则用 user（Windows `%APPDATA%/srt-enhancer`，POSIX `$XDG_CONFIG_HOME/srt-enhancer` 或 `~/.config/srt-enhancer`）。写入自动创建 `.srt-enhancer/`。
- `config show`/`plan`/`export` 返回 `storage`（scope、root、config_path、glossary_path、bundle_path）与 `needs_first_run`/`import_hint`。

## 导出包 `srte-export/v1`

`{"schema":"srte-export/v1","exported_at":"...","config":{...},"glossary":{...}}`。每次配置或个人库写入（无论 workspace 还是 user 作用域）都在该作用域目录生成/更新 `srte-export.json`。`export <file>` 可另存；`import <file> [--mode merge|replace]` 先校验后原子写入：`merge` 保留本机冲突键并列在 `config_conflicts`/`glossary_conflicts`，`replace` 整体覆盖；坏 schema 不改现有文件。全新环境无配置时先提示导入，再决定是否首次询问偏好。

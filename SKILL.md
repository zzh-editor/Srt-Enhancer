---
name: srt-enhancer
description: 优化或校正已有 SRT 字幕：口癖、ASR 纠错、术语与大小写、混排、标点、字幕块合并与语义断句；不用于转录、翻译、9:16 竖屏。
license: MIT
---
# SRT Enhancer
只增强已有 `.srt`。先运行 `python -B "<skill_dir>/scripts/srt_enhancer.py" check "<input.srt>"`；按 `references/workflow.md` 处理偏好、选包、查词、分段与分级审核；改动清单用正文 diff 表，question 只做简短决策；`plan`/`apply` 原子落盘并保留原文件。细节读 `references/review.md`、`configuration.md`、`data-packs.md`、`editing-rules.md`、`integration.md`。

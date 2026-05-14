---
name: gbrain-lite
description: >-
  基于 gbrain 协议的本地知识引擎（SQLite FTS5）。提供关键词搜索、Compiled Truth + Timeline
  双区页面格式、零 LLM 正则实体链接提取、双向链接。Agent 通过 CLI 调用。
license: MIT
---

# gbrain-lite 知识引擎

基于 gbrain 协议的知识引擎，SQLite FTS5 实现。Agent 通过 `execute` 调用 CLI 完成知识搜索、存储和实体提取。

## 何时使用

| 用户意图 | 触发条件 |
|---|---|
| 搜索知识 | 用户查找信息、问"有没有关于""帮我搜一下""之前记过" |
| 保存知识 | 用户想长期记住重要信息，希望以后能搜索到 |
| 浏览知识 | 用户想了解知识库有什么 |
| 构建图谱 | 后台定时 `extract all` 维护链接图 |

## CLI 命令

引擎脚本位于本 skill 的 `scripts/gbrain_lite.py`。

| 操作 | 命令 |
|---|---|
| 初始化 | `python3 scripts/gbrain_lite.py init [--data-dir PATH]` |
| 关键词搜索 | `python3 scripts/gbrain_lite.py search "<关键词>" [--limit N] [--data-dir PATH]` |
| 读取页面 | `python3 scripts/gbrain_lite.py get "<slug>" [--data-dir PATH]` |
| 写入页面 | `python3 scripts/gbrain_lite.py put "<slug>" --content "<markdown>" [--data-dir PATH]` |
| 列出页面 | `python3 scripts/gbrain_lite.py list [--type TYPE] [--limit N] [--data-dir PATH]` |
| 反向链接 | `python3 scripts/gbrain_lite.py backlinks "<slug>" [--data-dir PATH]` |
| 提取链接 | `python3 scripts/gbrain_lite.py extract all [--dry-run] [--data-dir PATH]` |
| 统计信息 | `python3 scripts/gbrain_lite.py stats [--data-dir PATH]` |

默认数据目录为 `./gbrain-data`，可通过 `--data-dir` 覆盖。

## 页面格式（gbrain 协议）

写入页面时内容需遵循 gbrain 的 markdown 格式：

```markdown
---
slug: people/alice
title: Alice Chen
type: people
tags: ["colleague", "designer"]
---

Compiled Truth 内容...

<!-- timeline -->
- 2026-03 初次见面
```

## 实体类型（type）

`type` 是知识图谱的节点分类，用于链接类型推断和筛选。

内置 8 种：`people`, `companies`, `meetings`, `concepts`, `projects`, `sources`, `media`, `notes`。

创建新类型的判断标准：**"以后会搜这类内容吗？还会有第二条同类吗？"** 两个 yes → 在 frontmatter 显式声明新 type（英文复数名词、小写连字符）。引擎自动注册。

详见 [references/protocol.md](references/protocol.md)。

## 红线

- 搜索无结果时如实告知用户
- 写入时 content 必须包含完整 frontmatter + compiled_truth
- 首次使用前必须 `init`（idempotent）

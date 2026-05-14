# gbrain-lite

> 将 Garry Tan 的 gbrain（TypeScript + Bun + PostgreSQL/pgvector）改造成的零依赖 Python SQLite FTS5 知识引擎 Agent Skill。

## 这是什么

gbrain-lite 是一个自包含的 Agent skill，为 AI Agent 提供本地知识库能力。它完整保留了 gbrain 的知识模型协议（Compiled Truth + Timeline 双区页面、零 LLM 正则链接提取、类型化实体图谱），但把存储层从 PostgreSQL 换成了 SQLite FTS5，运行时从 Bun 换成了 Python 3 标准库。零外部依赖，一个 `.py` 文件即可工作。

## 目录结构

```
gbrain-lite/
  SKILL.md               ← Agent skill 入口（Claude Code / DeepAgents 兼容）
  README.md              ← 本文件（人类阅读的文档）
  scripts/
    gbrain_lite.py       ← 引擎本体（~540 行，零依赖）
  references/
    protocol.md          ← gbrain 协议移植对照
```

## 快速开始

```bash
# 初始化知识库
python3 scripts/gbrain_lite.py init

# 写入一个页面
python3 scripts/gbrain_lite.py put "people/alice" --content '
---
title: Alice Chen
type: people
tags: [designer]
---
Alice is a UI/UX designer.

<!-- timeline -->
- 2026-03 First meeting
'

# 搜索
python3 scripts/gbrain_lite.py search "designer"

# 读取（含出向链接 + 反向链接）
python3 scripts/gbrain_lite.py get "people/alice"

# 反向链接
python3 scripts/gbrain_lite.py backlinks "people/alice"

# 统计
python3 scripts/gbrain_lite.py stats
```

## 能力清单

| 能力 | 命令 | 说明 |
|---|---|---|
| 初始化 | `init` | 创建 DB + 播种 8 种内置实体类型 |
| 关键词搜索 | `search <q>` | FTS5 全文搜索 + HTML 高亮片段 |
| 读取页面 | `get <slug>` | 返回完整页面 + links + backlinks |
| 写入页面 | `put <slug> --content` | 自动解析 frontmatter + 提取链接 |
| 列表浏览 | `list [--type T]` | 按类型筛选，按更新时间倒序 |
| 反向链接 | `backlinks <slug>` | 查询谁链向了这个页面 |
| 实体提取 | `extract all` | 扫描所有页面重新提取链接 |
| 统计信息 | `stats` | 页面/链接/类型分布 |

## 设计决策

| 决策 | 理由 |
|---|---|
| Python + sqlite3 FTS5 | Python 3 标准库自带，零安装 |
| 仅关键词搜索，无向量 | 80% 场景够用，不引入嵌入模型依赖 |
| 手动解析 YAML frontmatter | 避免引入 PyYAML |
| 实体目录动态扩展 | 硬编码白名单限制表达能力 |
| 需显式 `type:` 才注册 | 防 typo 污染 |

## 在其他 Agent 系统中使用

### Claude Code

放到 `~/.claude/skills/gbrain-lite/`，重启 Claude Code 后 Agent 自动加载 SKILL.md。

### DeepAgents / OpenClaw

将整个目录放入 activity 的 `skills/` 下，Agent 通过 `execute` 调用 `scripts/gbrain_lite.py`。

### 通用 Shell 集成

```python
import subprocess, json

def brain_search(query: str) -> list[dict]:
    r = subprocess.run(
        ["python3", "scripts/gbrain_lite.py", "search", query],
        capture_output=True, text=True, timeout=15
    )
    return json.loads(r.stdout)
```

## 与 gbrain 原版的关系

gbrain-lite **完整保留了 gbrain 的知识模型协议**，只替换了存储层：

| 协议元素 | 兼容 |
|---|---|
| Markdown 页面格式 | ✅ |
| Compiled Truth + Timeline | ✅ |
| `[Name](dir/slug)` 链接 | ✅ |
| `[[dir/slug\|Name]]` wikilink | ✅ |
| 14 条链接类型推断 | ✅ |
| 双向链接 | ✅ |
| 实体目录白名单 | ✅ + 动态扩展 |
| pgvector 向量搜索 | ❌（设计决策） |
| MCP 协议 | ❌（Agent 用 CLI） |

原版仓库：<https://github.com/garrytan/gbrain>（MIT）

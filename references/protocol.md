# gbrain 协议参考

gbrain-lite 遵循 gbrain (github.com/garrytan/gbrain) 的知识模型协议。本文件记录移植对照。

## 页面 Markdown 格式

```
---
type: concept
title: Do Things That Don't Scale
tags: [startups, growth]
---
Compiled truth content here...

<!-- timeline -->
Timeline entries here...
```

- YAML frontmatter: type, title, tags (可选), slug (可选)
- Compiled truth: frontmatter 之后、timeline sentinel 之前的内容
- Timeline: `<!-- timeline -->` 之后的内容

## 链接提取正则

### Markdown 链接格式

```
[Display Name](people/slug)
[Display Name](../people/slug.md)
```

### Wikilink 格式

```
[[people/slug]]
[[people/slug|Display Name]]
```

## 链接类型推断（14 条 + fallback）

| from_dir | to_dir | link_type |
|---|---|---|
| people | companies | works_at |
| people | people | knows |
| people | projects | works_on |
| people | concepts | interested_in |
| companies | people | employs |
| companies | companies | partnered_with |
| companies | projects | owns |
| projects | people | contributor |
| projects | companies | owned_by |
| projects | concepts | related_to |
| concepts | concepts | related_to |
| notes | people | mentions |
| notes | companies | mentions |
| notes | concepts | mentions |
| * | * | references (fallback) |

`references` 表示两页面有关联但具体关系推断不出。

## 动态实体目录

- init 时播种 8 种内置类型
- put 时若 frontmatter 显式声明非 `notes` 的 type，自动注册
- 链接提取正则从 DB 动态构建
- 从 slug 推断的 type 不注册（防 typo 污染）

## 存储差异

| 维度 | gbrain (原版) | gbrain-lite |
|---|---|---|
| 数据库 | PostgreSQL + pgvector | SQLite + FTS5 |
| 向量搜索 | pgvector HNSW | 不支持（仅关键词） |
| 双向链接 | brain_backlinks MCP 工具 | links + backlinks SQL 查询 |
| 实体目录 | 硬编码常量 | DB 动态扩展 |
| 运行时 | Bun (TypeScript) | Python 3 标准库 |
| 体积 | ~60MB (编译后) | ~18KB (源码) |

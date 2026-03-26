# Memory - 记忆系统

eiClaw 提供混合搜索记忆系统，结合 TF-IDF 和向量搜索。

## 记忆类型

### 1. Evergreen 记忆

长期记忆，不会被自动清除：

```python
memory_store.write_memory(
    content="重要信息",
    category="evergreen"
)
```

### 2. Daily 记忆

每日记忆，按日期组织：

```python
memory_store.write_memory(
    content="用户对话摘要",
    category="daily"
)
```

## 搜索

### 混合搜索

结合关键词和语义搜索：

```python
results = memory_store.hybrid_search(
    query="查询内容",
    top_k=5
)
```

## 工作区配置

### MEMORY.md

配置记忆系统行为：

```markdown
# Memory Settings

- auto_save: true
- max_daily_entries: 100
```

## REPL 命令

```
/memory   # 查看记忆统计
```

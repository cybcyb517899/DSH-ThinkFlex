# Phase 4 — 记忆系统

- 日期：2026-12-20
- 后端：`dsh_neuron.memory.SQLiteMemoryEngine`
- 存储：单个 SQLite 数据库（`memories` 表 + 索引）
- 范围：情景、语义与推理记录，支持跨任务检索

## 1. 目标

任务书的 Phase 4 要求“跨任务经验记录与检索”。本实现新增一个
持久化、无依赖的记忆后端，包含三种记录类型：

| 类型 | 生产者 | 内容 |
|---|---|---|
| `episode` | `MemoryService.remember_snapshot`, `GovernorSession.persist_memory` | 任务、预算、状态、决策、验证、最终原因 |
| `semantic` | `MemoryService.remember_semantic` | 显式事实/断言，或引用载荷 |
| `reasoning` | `reasoning_record_from_snapshot` | 压缩后的轮次、决策、状态与验证历史 |

该存储有意保持简单且确定。它不使用嵌入、向量数据库
或语言模型进行检索。

## 2. 表结构

```sql
CREATE TABLE memories (
    record_id  TEXT PRIMARY KEY,
    task_id    TEXT NOT NULL,
    kind       TEXT NOT NULL,
    summary    TEXT NOT NULL,
    payload    TEXT NOT NULL,   -- JSON
    created_at TEXT NOT NULL,   -- ISO-8601
    tags       TEXT NOT NULL    -- JSON list
);
```

索引：`(kind, created_at DESC)` 与 `(created_at DESC)`。

`store()` 以 `record_id` 为键执行 upsert。载荷与标签使用
`ensure_ascii=False` 序列化，因此中文文本在数据库中仍可读。

## 3. 公共 API

```python
from dsh_neuron.memory import SQLiteMemoryEngine, MemoryService

engine = SQLiteMemoryEngine(r"C:\Users\you\.dsh\neuron-memory.sqlite3")
service = MemoryService(engine)

service.remember_semantic(
    "fact-1",
    "task-1",
    "AcmeDB 2.4.1 is the latest release",
    payload={"version": "2.4.1"},
    tags=["database"],
)

hits = engine.search("acmedb 2.4.1", limit=5, kind="semantic", tags=["database"])
recent = engine.recent(limit=10, kind="episode")
record = engine.get("fact-1")
engine.close()
```

### 检索语义

- 查询按空白分词，并忽略大小写匹配。
- **所有**查询词都必须出现在摘要、标签或载荷中。
- 命中按 token 出现的位置计分：摘要 (3)、标签 (2)、载荷 (1)，然后
  按分数与时间倒序排序。
- `kind` 与 `tags` 是可选过滤器；请求的所有标签都必须存在。
- 空查询交给 `recent()`。

这些规则确定且开销低。它们是词法基线，不是语义
检索；见下文“局限”。

## 4. Governor 与 DSH 集成

### Python / GovernorSession

`GovernorSession` 现提供：

```python
records = session.persist_memory()          # episode + reasoning by default
hits = session.recall("AcmeDB 2.4.1")       # cross-task search
```

`persist_memory(include_reasoning=False)` 只保存 episode。使用默认的
`NullMemoryEngine` 时，这些调用是安全的空操作，因此现有调用方无需改动。

### Sidecar JSON-lines 操作

`dsh_neuron.sidecar` 接受三个新操作：

```json
{"id": 1, "op": "memory_persist", "key": "agent-1"}
{"id": 2, "op": "memory_search", "query": "AcmeDB 2.4.1", "limit": 5, "kind": "episode", "tags": ["database"]}
{"id": 3, "op": "memory_recent", "limit": 10, "kind": "reasoning"}
```

要在 sidecar 进程中启用持久化，请在启动前把 `DSH_NEURON_MEMORY_DB` 设为 SQLite
路径：

```powershell
$env:DSH_NEURON_MEMORY_DB = "$env:USERPROFILE\.dsh\neuron-memory.sqlite3"
python -m dsh_neuron.sidecar
```

未设置该环境变量时，sidecar 保持之前的空操作行为。

当前 DSH 插件尚未提供专用的 `neuron_memory*` 工具；
sidecar 操作已就绪，留待后续插件/UI 接线。

## 5. 验证

`tests/test_memory.py` 覆盖：

- 存储/读取/计数与 upsert；
- token 检索、kind 与 tag 过滤；
- 时间倒序与删除；
- 重新打开后文件持久化仍然有效；
- 通过 `MemoryService` 创建 episode 与 reasoning；
- 语义记录；
- `GovernorSession.persist_memory()` 与 `recall()`；
- sidecar 的 `start → memory_persist → memory_search/recent` 往返；
- 记忆引擎为 `NullMemoryEngine` 时的安全行为。

本阶段完整 Python 测试套件运行结果为 `Ran 160 tests ... OK`。

## 6. 局限与后续步骤

- 检索是词法的；同义词与改写需要未来的嵌入/重排层。
- 目前还没有保留策略、大小上限、静态加密或脱敏处理。在
  加入这些控制之前，不要在记忆中存储密钥、凭证或私人数据。
- 记录不会自动检索进任务 prompt；`session.recall()` 必须
  显式调用，或在未来的集成中接入 `start_task`。
- Sidecar 记忆通过环境变量按需开启。插件工具与按 Profile 的
  数据库路径仍待添加。
- SQLite 对单进程友好；多进程并发写入依赖
  SQLite 锁，在更大规模下可能需要专用服务或队列。

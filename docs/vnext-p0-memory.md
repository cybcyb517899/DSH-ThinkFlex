# vNext P0：Memory v2（中文可召回 + 结论优先）

> 日期：2026-12-26
> 对应设计：`docs/vnext-architecture.md` §5（Memory v2）、§10（迁移路线 P0）、§17（评审意见第 1 条）

## 做了什么

| 文件 | 改动 |
|---|---|
| `dsh_neuron/memory/tokenize.py`（新） | 中文分词与概念扩展：概念词表最长匹配 + CJK 二元组回退 + 拉丁词拆分（camelCase / snake_case / 版本号）+ 停用词过滤；`concepts_in()` 提供同义词概念命中 |
| `dsh_neuron/memory/interface.py` | `MemoryRecord` 增加 v2 字段（problem / root_cause / fix / evidence / outcome / entities / last_used_at / use_count / stale）；`record_from_session()` 改为结论优先摘要 |
| `dsh_neuron/memory/sqlite_store.py` | 新增 `meta` 列（自动迁移旧库）；`search()` 改为加权计分 + IDF + 阈值；新增 `search_scored()`、`touch()`；默认不召回 `stale` 记录 |
| `dsh_neuron/sidecar.py` | `_memory_hints()` 只在分数 ≥ θ_inject（现 0.65） 时自动注入，注入总长 ≤ 300 字符，并记录 `score`；命中时更新 `use_count` / `last_used_at` |
| `tests/test_memory_v2.py`（新） | 18 个用例：中文换说法召回、无关不召回、结论进提示、英文换说法、结论优先摘要、旧库迁移、stale 过滤、sidecar 注入门控 |

## 计分口径

查询词权重：概念词/同义词 2.0，普通拉丁词 1.0，CJK 回退二元组 0.5；再乘 IDF。
每条记录按最佳字段计命中系数：summary/tags/entities 1.0，仅概念命中 0.9，仅 payload 命中 0.25。

计分（2026-12-27 修订）：原口径 `score = Σ(命中权重) / Σ(全部查询权重)` 会被换说法问句里大量未命中的回退二元组稀释，外部基准（24 条中文换说法）召回只有 4/24。现改为：

- 有强词（概念词/拉丁词，权重 ≥ 1）时：`score = min(1, Σ命中权重 / Σ强词权重)`，回退二元组只加分子、不进分母；
- 无强词（纯二元组换说法）时：`score = Σ命中权重 / (Σ命中权重 + 2)` 饱和绝对分；短关键词查询（≤3 词）取与命中比例的较大者。

- 召回阈值 `θ_recall = 0.45`（`search()` 默认）
- 注入阈值 `θ_inject = 0.65`（sidecar 自动注入）
- 低分记录仍可通过 `memory_search` 手动查询，不推入模型上下文

## 结论优先摘要

```
问题：排查支付服务重复扣款，根因是回调没有做幂等处理；结论：回调按订单号加幂等键（任务已完成）
```

无结论时保持旧行为（摘要等于任务文本），因此既有测试与既有记忆不受影响。

## 验证

- Python：`285 tests OK`（含 P1 门控与计分修订回归用例）
- 外部基准（24 条中文换说法 / 20 条无关 / 8 条近似干扰）：召回 20/24 = 83%，无关误召回 0/20，召回含结论 20/20，近似干扰召错 3/8（同领域单实体词仍是主要弱点；阈值在同一基准上校准，有过拟合风险，记忆库变大后需用留出集复测）
- 插件：`node tests/plugin.test.mjs` → `plugin integration tests passed`
- fail-closed：`node tests/failclosed.test.mjs` → `fail-closed integration test passed`
- 嵌入副本：`node dsh_plugin/scripts/sync-python.mjs` 已同步

## 2026-12-29 补通用概念词组

概念词表新增 4 组通用技术概念（垃圾回收/GC、分页/翻页、密码哈希/散列/加盐、限流/令牌桶），让口语说法与记录里的术语互通。验收顺序防过拟合：先写全新留出集 v2（新记忆、新换说法，仓库外冻结）并跑未改代码基线，再补词复跑，不针对新题改题或调参。

| 集 | 补词前 | 补词后 | 无关误召回 | 近似召错 | 召回含结论 |
|---|---|---|---|---|---|
| 全新留出集 v2 | 18/24 = 75% | 20/24 = 83% | 0/20 | 1/8 | 20/20 |
| 旧留出集（2026-12-28） | 19/24 = 79% | 22/24 = 92% | 0/20 | 5/8 | 22/22 |
| 原 P0 基准 | 20/24 = 83% | 20/24 = 83% | 0/20 | 3/8 | 20/20 |

剩余漏召回多为纯口语、无概念词的问法（如“每秒能过的量”“越翻越对不上”），以及概念词表未覆盖的领域（证书握手、浮点精度）；同领域近似干扰召错仍是主要弱点。

## 边界（还没做的）

- 本阶段只做词法与同义词概念匹配，不接 embedding；换说法若完全落在概念词表之外仍可能召不回，词表需要按领域逐步补。
- 去重合并、结论冲突标 `stale`、Method Memory（§14）、Preference Memory（§12）尚未实现；`stale` 字段与过滤已就位，供后续阶段使用。
- 三态门控（BYPASS / WATCH / INTERVENE）仍是下一阶段 P1，本阶段没有改动插件的协议前缀与每轮上报行为。

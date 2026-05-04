# Chain Narrative Packet

## 目标

`chain` 当前的核心问题不是“新闻不够多”，而是输入仍然是松散字符串。
现有实现会先把多来源文本摊平成叙事文本，再做关键词命中和固定节点排序：

- `ChainAnalyst.extract_narratives()` 主要做关键词命中
- `ChainAnalyst.analyze_narrative()` 主要做关键词 overlap 后的 `top_node` 选择
- `ChainAnalystAgent.run_selection()` 在没有结构化叙事时直接进入
  “缺少足够明确的产业链叙事输入”

对应代码：

- `wyckoff_quant/core/chain_analyst.py`
- `wyckoff_quant/agents/main_selection_agents.py`

`NarrativePacket` 的目的，是把“原始文本”升级为“可证伪、可追踪、可补数”的叙事输入。

## 设计原则

- 保持兼容：旧 `narrative` 仍可保留，作为 `raw_text`
- 轻量优先：不用重知识图谱，只抽最关键的结构化字段
- 可证伪：每条叙事必须写出什么会让它失效
- 可治理：`official` 正式库继续只读，agent 只写候选与观察区
- 可补数：把“还缺什么数据”写进 `validation.required_data_types`

## 顶层字段

| 字段 | 必填 | 作用 |
| --- | --- | --- |
| `schema_version` | 是 | 当前 schema 版本，初版固定为 `1.0` |
| `narrative_id` | 是 | 叙事唯一 ID，便于请求、观察日志、shadow 结果串联 |
| `observed_at` | 是 | agent 首次看到这条叙事的时间 |
| `source` | 是 | 来源类型、标题、URL、可信度等元信息 |
| `summary` | 是 | 一句话概括叙事，不要写成长段新闻原文 |
| `topic_entities` | 是 | 提到的行业、产品、材料、设备、政策、公司等实体 |
| `causal_chain` | 是 | 叙事如何沿产业链传导 |
| `hypothesis` | 是 | 为什么现在成立、利润落在哪、什么会证伪 |
| `evidence` | 是 | 支撑或反对叙事的证据清单 |
| `validation` | 是 | 当前需要补哪些数据，什么条件算确认或否定 |
| `raw_text` | 否 | 原始文本，兼容当前 `narrative` 文本输入 |
| `revision` | 否 | 后续人工或 agent 修订痕迹 |

## 关键嵌套字段

### `source`

- `type` 是来源类别，不是真伪判断
- `credibility` 是来源先验可信度，不代表内容已被证实
- `published_at` 和 `observed_at` 分开保存，便于判断新鲜度与滞后

### `topic_entities`

每个实体至少应包含：

- `name`
- `entity_type`

常见 `entity_type`：

- `industry`
- `product`
- `material`
- `equipment`
- `technology`
- `company`
- `policy`
- `market_theme`

### `causal_chain`

这里不是情绪描述，而是产业链传导关系。
最小单位是：

- `from_entity`
- `relation`
- `to_entity`
- `impact`

例如：

- `AI服务器需求 -> demand_pull -> 高速光模块 -> price_up`
- `量产爬坡 -> capacity_constraint -> 谐波减速器 -> lead_time_up`

### `hypothesis`

这是 packet 的核心。

| 字段 | 作用 |
| --- | --- |
| `why_now` | 为什么这条叙事是“现在”而不是“长期常识” |
| `stage` | 所处阶段，如 `catalyst` / `diffusion` / `pricing` / `capacity` / `exhaustion` |
| `mechanism` | 叙事成立的产业链机制 |
| `value_capture` | 利润或议价权最终会落在哪一环 |
| `invalidation` | 出现什么现象后，叙事应降级或否定 |
| `time_horizon` | 预期交易窗口 |
| `candidate_chains` | 当前最可能对应的产业链候选 |

`candidate_chains[].chain_id` 可以为空。
对于未进入正式库的新主链，先只写 `chain_name` 和原因，不要强行给正式 ID。

### `evidence`

一条证据至少应说明：

- 支撑什么 claim
- 属于什么关系类型
- 是支持还是反对
- 强度多大
- 来自哪个 source ref

`polarity` 只表示“对叙事 claim 的方向”，不表示新闻情绪。

### `validation`

这里决定 `chain` 之后是继续交易、继续观察，还是直接阻塞。

- `required_data_types`
  对齐当前项目已有的开放式数据请求命名，例如：
  - `ths_concept_list`
  - `ths_industry_stock_list`
  - `company_gross_margin`
  - `supplier_customer_concentration`
  - `capacity_utilization`
- `confirm_criteria`
  写“满足什么条件可以进入下一步”
- `disconfirm_criteria`
  写“满足什么条件应降级或取消”

## 和当前实现的映射关系

| 当前字段 / 结果 | `NarrativePacket` 对应字段 |
| --- | --- |
| `narrative` | `raw_text` + `summary` |
| `matched_keywords` | `topic_entities` + `evidence` |
| `top_node` | `hypothesis.candidate_chains[0]` 的 `key_node_roles` / `node_hint` / `reason` |
| `related_codes` | `candidate_chains[].key_stock_codes` |
| `missing_data_types` | `validation.required_data_types` |
| `blocking_reason` | 从 `validation` 缺口和证伪条件派生 |

## 最小迁移策略

### 阶段 1

- 上游资讯抽取层开始产出 `NarrativePacket`
- `chain` 还允许继续吃旧字符串
- 如果只有旧字符串，则自动包装成最小 packet：
  - `summary = 原字符串截断`
  - `raw_text = 原字符串`
  - 其他字段尽量从关键词补全

### 阶段 2

- `analyze_narrative()` 升级成“优先吃 packet，回退吃 raw_text”
- `missing_data_types` 改从 `validation.required_data_types` 计算
- `blocking_reason` 改成更具体的缺口说明

### 阶段 3

- `candidate_chains` 与 `runtime/chain_library/candidate/` 联动
- `official` 库继续只通过人工批准写入

## 治理边界

`NarrativePacket` 只是输入 contract，不是正式知识库。

- agent 可以写：
  - `candidate/`
  - `observation_log/`
  - `pending_promotion/`
- agent 不可以直接写：
  - `official/`

这是为了避免“新闻直接改正式产业链知识库”的治理风险。

## 示例文件

- `docs/examples/chain-narrative-packet-ai-computing.json`
- `docs/examples/chain-narrative-packet-emerging-robotics.json`
- `docs/schemas/chain-narrative-packet.schema.json`

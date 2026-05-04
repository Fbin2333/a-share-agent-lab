# 主策自我进化安全合约

日期：2026-04-29

## 目标

允许主策把复盘经验沉淀成可复用资产，同时禁止它们在无人审计时破坏主策略、交易桥、账本或源码。

## 分层模型

1. 经验层：主策可自动写入 `runtime/agent_skills/<agent_id>/`，包括 patterns、nudge、absorbed insights、base capability decisions。
2. 参数层：主策只能把已验证的安全参数写成 shadow 实验，落到 `runtime/selection_agents/agents/<agent_id>/active_experiments.json`。
3. 影子层：shadow 只继承父主策 class，并只应用白名单里的数值配置；shadow 的表现由模拟盘和 performance tracker 评估。
4. 提案层：涉及新 provider、新数据源、源码 patch、风控/账本/执行桥修改时，只能生成 proposal，不能自动合入。
5. 晋升层：shadow 或 proposal 只有在测试、回测、影子表现和审批都通过后，才允许转成正式代码改动。

## 自动允许

- 写自己的 `runtime/agent_skills/<agent_id>/`。
- 写自己的安全 shadow 配置。
- 写 `runtime/branch_proposals/` 或 `runtime/agent_evolution_proposals/` 供审阅。

## 自动拒绝

- 修改 `.py` 源码、调度器、执行桥、模拟盘账本、飞书 webhook、密钥或 runtime 外路径。
- shadow 继续繁殖 shadow。
- 未注册主策、`can_branch=false` 主策、非 generation-0 主策创建 active shadow。
- `config_overrides` 包含 callable/provider/path/API key/外部数据源等非白名单字段。
- 参数超出安全范围，例如仓位超过上限、阈值离谱、试验期过短或淘汰阈值过高。

## 当前代码门禁

核心实现：`wyckoff_quant/core/agent_evolution_guard.py`

门禁覆盖：

- 只允许注册表里 `generation=0` 且 `can_branch=True` 的主策自动写 shadow。
- 每个主策最多 3 个活跃 shadow。
- `shadow_agent_id` 必须是安全 ID，不能带路径。
- `base_agent_id` 必须等于当前主策，防止跨主策写配置。
- `requires_approval=true` 的实验不能进入 active experiments。
- 保存和加载 active experiments 都会校验；手工写入的危险配置也不会被主策构建器加载。
- 被拒绝的 evolution 会写入 `runtime/selection_agents/agents/<agent_id>/evolution_rejections.jsonl`。

## 白名单参数

当前只开放以下类型的数值参数：

- `wyckoff`：`top_n`、`backup_count`、`open_local_score_threshold`、`open_buy_required_extra_hits`
- `chan`：`prefilter_top_n`、`open_total_threshold`
- `wkfnew`：`min_total_hits`、`top_n`、`review_top_n`、`open_score_threshold`
- `duanxian-king`：`top_n`、`review_top_n`、`open_score_threshold`
- `chain`：`max_narratives`、`max_candidates_per_narrative`、`open_confidence_threshold`
- `pankou`：`top_n`、`review_top_n`、`buy_threshold`、`watch_threshold`、`exclude_threshold`、`max_risk_count`、`evidence_min_count`
- `zihan`：`selection_pool_size`、`review_top_n`、`buy_position_pct`、`review_gap_limit_pct`

## 晋升原则

shadow 跑赢父策略不等于自动改代码。晋升必须满足：

- 试验期满。
- 样本量足够。
- 收益、回撤、换手、误杀率不劣化。
- 相关单测、compile、目标回测通过。
- 生成代码 patch 后进入人工或显式审批流程。

## 失败行为

任何不确定情况都默认降级为 proposal 或 reject，不影响主策当前买卖规则。主版本继续运行，shadow 失败只会退役，不会覆盖主策略。

# Wyckoff Quant

`wyckoff-quant` 是一个本地 A 股研究工作台。

你可以把它理解成：一组会看市场、筛股票、记录模拟盘、整理复盘材料的工具。它不是“自动赚钱机器”，也不保证预测正确；它的价值是把每天该看的数据和判断步骤固定下来，让人和 AI 都能按同一套流程复盘。

## 这个项目解决什么问题

从第一性原则看，一个股票研究工具至少要回答三件事：

1. 今天市场环境适不适合进攻？
2. 哪些方向、板块、主线更强？
3. 具体股票有没有买点、风险点，是否值得放进模拟盘观察？

`wyckoff-quant` 就是围绕这三件事搭起来的。

## 它能做什么

- 生成每日候选股票池：把同花顺、本地日线、板块和新闻信息整理成候选名单。
- 运行多条主策：让不同策略从不同角度看市场，互相独立记录结果。
- 做七层涅槃巡检：按“市场许可、资金强弱、主线、盘中确认、个股角色、买点、执行”逐层判断。
- 管理模拟盘：每条主策有独立账户，记录买入、卖出、持仓和盈亏。
- 输出给 AI 使用：结果会整理成稳定的文本或 JSON，方便 Codex、Claude、OpenClaw 等继续分析。
- 保存复盘材料：运行结果会写到 `runtime/`，项目记忆会写到 `.ai/`。

## 它不能做什么

- 不能保证赚钱。
- 不能替你承担真实交易风险。
- 不能在数据源断开时凭空得到可靠结论。
- 不能替代人工确认，尤其是实盘交易前的风险检查。

本项目只适合作为研究、模拟盘和辅助决策工具，不构成投资建议。

## 完全不懂编程怎么用

最简单的方法是让 AI 帮你跑。你可以直接对 Codex、Claude 或 OpenClaw 说：

```text
进入 wyckoff-quant，查看今天主策持仓。
```

```text
进入 wyckoff-quant，读取每日选股缓存，给我用普通话解释结果。
```

```text
进入 wyckoff-quant，运行七层涅槃巡检，但不要下单，只看分析。
```

如果你愿意自己复制命令，先进入项目目录：

```bash
cd <local-wyckoff-quant-path>
```

查看主策持仓：

```bash
.venv/bin/python wyckoff_quant/scripts/main_positions.py --scope main --format delivery
```

读取已经生成好的每日选股缓存：

```bash
.venv/bin/python wyckoff_quant/scripts/daily_screener.py --cache-only
```

重新运行每日选股，并写入缓存：

```bash
.venv/bin/python wyckoff_quant/scripts/daily_screener.py --write-cache
```

运行七层涅槃巡检，但不交给模拟盘执行：

```bash
.venv/bin/python scripts/run_master_strategy_auto.py --no-paper --format prompt
```

列出当前主策：

```bash
.venv/bin/python wyckoff_quant/scripts/main_selection.py \
  --payload '{"action":"list_agents"}' \
  --format prompt
```

## 第一次安装

如果本机还没有 `.venv`，先创建 Python 环境并安装依赖：

```bash
cd <local-wyckoff-quant-path>
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

依赖很少，主要是：

- `requests`：访问公开数据接口
- `beautifulsoup4`：解析网页内容
- `gnews`：新闻检索
- `openai` / `anthropic`：给 AI 裁判或外部模型预留接口

## 项目里的“主策”是什么

主策可以理解成“一套独立的选股和复盘方法”。每个主策都有自己的候选、模拟盘账户和复盘记录。

当前正式主策包括：

| 编号 | 名称 | 直白理解 |
| --- | --- | --- |
| 1 | 维科夫 | 看结构、吸筹、突破和风险 |
| 2 | 缠策 | 偏缠论和情绪结合 |
| 3 | 新维科夫 | 新版漏斗式 Wyckoff 判断 |
| 4 | 产业链议价权 | 看产业链叙事和利润落点 |
| 5 | 短线王 | 偏短线强势和低吸 |
| 6 | 盘口解密 | 看盘口、分时和资金行为 |
| 7 | 子涵反转 | 看超跌反转共振 |
| 8 | 超跌锤子 | 周线弱势后出现锤子反转 |
| 9 | 超跌吞没 | 周线弱势后出现吞没反转 |
| 10 | 止跌放量 | 下跌后放量止跌 |
| 11 | 五日线收复 | 跌后重新站回五日线 |
| 12 | 跳空反包 | 跳空或反包式反转 |
| 13 | 涅槃 | 七层自动主策巡检 |

## 七层涅槃在看什么

涅槃主策会把一次判断拆成七层：

1. 市场许可：今天能不能进攻。
2. 流动性：钱是否集中在少数方向。
3. 主线识别：今天最强的方向是什么。
4. 盘中确认：开盘后主线是否兑现。
5. 个股角色：这只股票是龙头、跟风，还是噪音。
6. 结构买点：有没有合理买点和失效位。
7. 执行桥：是否允许买入、观察、减仓或取消。

这样做的目的，是避免只因为一只股票看起来热闹就直接冲进去。

## 重要文件夹

| 路径 | 用途 |
| --- | --- |
| `wyckoff_quant/data/` | 数据接入，比如同花顺、本地缓存、行情 |
| `wyckoff_quant/core/` | 核心判断逻辑，比如市场、主线、买点、模拟盘 |
| `wyckoff_quant/agents/` | 各个主策 |
| `wyckoff_quant/interfaces/` | 给 AI 和脚本调用的稳定接口 |
| `wyckoff_quant/scripts/` | 可以直接运行的命令入口 |
| `runtime/` | 每天生成的结果、缓存、模拟盘状态 |
| `tests/` | 自动测试 |
| `.ai/` | 给 Claude、Codex、OpenClaw 共用的项目记忆 |

一般用户只需要关心 `scripts/` 和 `runtime/`。

## 常见结果在哪里

- 每日选股结果：`runtime/reports/daily_screener/latest.json`
- 主策运行结果：`runtime/selection_agents/`
- 七层涅槃结果：`runtime/master_strategy_auto/latest.json`
- 模拟盘账本：`runtime/paper_trading/state.json`
- 项目当前重点：`.ai/current-focus.md`
- 项目变更记录：`.ai/change-log.md`

这些文件通常不需要手工修改。要看结果，优先用上面的命令或让 AI 帮你解释。

## 开发者和 AI 协作规则

如果你是人类开发者或 AI agent，开工前先读：

1. `CLAUDE.md`
2. `AGENTS.md`
3. `.ai/README.md`
4. `.ai/project-memory.md`
5. `.ai/current-focus.md`
6. `.ai/change-log.md`

这个仓库默认由多个 AI 轮流协作，实质改动前要先看当前分支和工作树：

```bash
git status
git branch --show-current
```

推荐从稳定分支切任务分支：

```bash
./scripts/start_ai_branch.sh codex readme-update
```

## 验证项目是否还能跑

运行全部测试：

```bash
.venv/bin/python -m unittest discover -s tests -v
```

只改文档时通常不用跑全量测试，但至少应该检查文档改动没有明显格式问题。

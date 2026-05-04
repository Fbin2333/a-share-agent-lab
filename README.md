<p align="center">
  <br>
  <strong>A-share Agent Lab</strong>
  <br>
  <span>一个面向 A 股研究的多 Agent 本地工作台</span>
  <br><br>
  <a href="https://github.com/Fbin2333/a-share-agent-lab">
    <img alt="GitHub repo" src="https://img.shields.io/badge/GitHub-a--share--agent--lab-181717?style=for-the-badge&logo=github">
  </a>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white">
  <img alt="Agents" src="https://img.shields.io/badge/Multi--Agent-Research-6C5CE7?style=for-the-badge">
  <img alt="Paper trading" src="https://img.shields.io/badge/Paper--Trading-Only-00A676?style=for-the-badge">
</p>

> 把每天该看的市场环境、主线方向、个股结构、模拟盘动作和复盘证据固定成一套可重复的 Agent 工作流。

`A-share Agent Lab` 源自 `wyckoff-quant`，是一个 public-safe 版本：保留核心源码、测试和必要文档，不包含私有运行数据、历史 token、账本、`.ai` 协作记忆或本机凭据。

它不是自动赚钱机器，也不构成投资建议。它的定位是：让人和 AI 用同一套流程做研究、模拟盘观察和复盘。

## 为什么做这个项目

股票研究至少要回答三个问题：

| 问题 | 项目里的对应能力 |
| --- | --- |
| 今天能不能进攻？ | 市场许可、流动性、主线识别 |
| 哪些票值得进入候选？ | 多主策 selection、每日候选池、新闻/板块/本地日线证据 |
| 买、卖、观察还是取消？ | 结构买点、执行桥、模拟盘、readiness / rehearsal dry-run |

这个项目把这些问题拆成可审计的步骤，而不是让一个大模型直接拍脑袋给结论。

## Quickstart

```bash
git clone https://github.com/Fbin2333/a-share-agent-lab.git
cd a-share-agent-lab

python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

查看当前主策列表：

```bash
.venv/bin/python wyckoff_quant/scripts/main_selection.py \
  --payload '{"action":"list_agents"}' \
  --format prompt
```

查看主策模拟盘持仓：

```bash
.venv/bin/python wyckoff_quant/scripts/main_positions.py \
  --scope main \
  --format delivery
```

运行七层巡检，但不进入模拟盘执行：

```bash
.venv/bin/python scripts/run_master_strategy_auto.py \
  --no-paper \
  --format prompt
```

运行测试：

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## 核心能力

| 能力 | 说明 | 入口 |
| --- | --- | --- |
| 多主策 Agent | Wyckoff、缠论、盘口、产业链、反转模板等多条独立策略 | `wyckoff_quant/agents/` |
| 七层研究链 | 市场许可 -> 流动性 -> 主线 -> 盘中确认 -> 个股角色 -> 买点 -> 执行桥 | `wyckoff_quant/core/` |
| 模拟盘账本 | 多策略隔离账户，记录持仓、订单和盈亏 | `wyckoff_quant/core/paper_trading_engine.py` |
| AI 稳定接口 | 把结果整理成 prompt / JSON，方便 Codex、Claude、OpenClaw 调用 | `wyckoff_quant/interfaces/` |
| Readiness / Rehearsal | 连续执行前的 dry-run 判断，不授权真实交易 | `main_selection_readiness.py` / `main_selection_rehearsal.py` |
| Web 只读快照 | 从公开 dashboard snapshot 渲染只读运营台 | `main_selection_dashboard_*` |

## 工作流

```mermaid
flowchart LR
  Data["Data providers<br/>TDX / Eastmoney / THS local context"] --> Facts["Research facts<br/>market / liquidity / mainline / structure"]
  Facts --> Agents["Strategy agents<br/>selection / review / close / reflection"]
  Agents --> Events["Public events<br/>observations / intents / rejections"]
  Events --> Paper["Isolated paper trading<br/>orders / positions / PnL"]
  Events --> Views["Read models<br/>dashboard / prompt / JSON"]
```

## 主策是什么

主策可以理解成一套独立的研究和复盘方法。它们共享基础数据层，但保留自己的候选、判断和模拟盘账户。

| 主策 | 直白理解 |
| --- | --- |
| `wyckoff` | 看结构、吸筹、突破和风险 |
| `chan` | 缠论与情绪结合 |
| `wkfnew` | 新版漏斗式 Wyckoff 判断 |
| `chain` | 产业链叙事与利润落点 |
| `pankou` | 盘口、分时和资金行为 |
| `zihan` | 超跌反转共振 |
| `nirvana` | 七层自动巡检主策 |
| reversal family | 锤子、吞没、放量止跌、五日线收复、跳空反包等反转模板 |

## 七层巡检

七层链路的目标是让一次判断可拆解、可复盘、可拒绝。

1. 市场许可：今天是否适合进攻。
2. 流动性：资金是否集中到少数方向。
3. 主线识别：市场最强方向是什么。
4. 盘中确认：开盘后主线是否兑现。
5. 个股角色：龙头、跟风、旧龙回流，还是噪音。
6. 结构买点：买点、失效位和风险标签。
7. 执行桥：买入、观察、减仓、取消或拒绝。

## 项目结构

```text
wyckoff_quant/
  agents/       # 多主策 Agent
  core/         # 市场、主线、买点、模拟盘、治理规则
  data/         # 行情、本地缓存、同花顺/东方财富/TDX provider
  interfaces/   # AI 和脚本调用的稳定接口
  scripts/      # 可直接运行的 CLI 入口
tests/          # 回归测试和契约测试
docs/           # 架构和 contract 文档
```

运行时会生成 `runtime/`，但它不属于公开源码的一部分。真实账本、缓存、账号、私有复盘和本机环境变量都应留在本地。

## 给 AI 的使用方式

可以直接把项目交给 Codex、Claude、OpenClaw 这类工具，让它们调用 CLI：

```text
进入 a-share-agent-lab，查看当前主策列表，并解释每个主策的作用。
```

```text
运行七层巡检，但不要执行模拟盘，只输出 prompt 格式结论。
```

```text
查看主策模拟盘持仓，用普通话解释哪些是观察仓位，哪些是风险仓位。
```

## 安全边界

- 默认只做研究和模拟盘，不做真实交易。
- 连续执行相关入口先走 readiness / rehearsal / orchestration dry-run。
- Agent 只提交观察、候选、意图或拒绝原因；账本写入由模拟盘引擎统一处理。
- public 输出不应包含私有推理、原始评论、用户标识、本机路径、token、账本现金明细或未审模型推理。
- 本仓库不包含历史运行数据和私有配置；如果你 fork 后接入真实数据源，请把 `.env*`、`runtime/`、数据库、token 和私钥继续排除在 Git 之外。

## 常用命令

```bash
# 每日候选池
.venv/bin/python wyckoff_quant/scripts/daily_screener.py --cache-only

# 主策持仓
.venv/bin/python wyckoff_quant/scripts/main_positions.py --scope main --format delivery

# 七层自动巡检，禁用 paper 执行
.venv/bin/python scripts/run_master_strategy_auto.py --no-paper --format prompt

# 连续执行 readiness dry-run
.venv/bin/python wyckoff_quant/scripts/main_selection.py \
  --payload '{"action":"build_continuous_execution_readiness"}' \
  --format prompt

# 全量测试
.venv/bin/python -m unittest discover -s tests -v
```

## 免责声明

本项目仅用于研究、学习、模拟盘和流程自动化验证，不构成任何投资建议。A 股市场风险高，任何真实交易都需要你自己独立判断并承担结果。

# Cross Project Dependency Contracts

Date: 2026-04-30

This document records external workspace dependencies that can be broken by a
`wyckoff-quant` refactor. It is intentionally about runtime contracts, not about
general project mentions.

## Scan Scope

Scanned under `<local-playground-path>` while excluding noisy generated
or archived paths such as `.git`, `.venv`, `node_modules`, `dist`, `build`,
`runtime`, Python cache folders, and Aidate historical session archives.

Projects checked:

- Runtime trading/research projects: `ai-hedge-fund`, `douyin-stock-signal-tracker`
- News/briefing projects: `morning-brief`, `newsnow`
- Tooling/content projects: `xhs-content-ops`, `claw-code-parity`, `ralph`,
  `personal-ai-wiki`, `douyin-creator-tools`, `kids-word-video-pipeline`,
  `android-qa-voice-bot`
- Residual paths and worktrees: `<local-playground-path>/wyckoff_quant`,
  `wyckoff-quant-codex-add-main-strategies`, `wyckoff-quant-codex-main-strategy-scan`

## Runtime Dependencies

### `ai-hedge-fund`

Status: real runtime dependency.

Dependency modes:

- Optional market-data backend:
  - `ai-hedge-fund/src/data/market_data.py`
  - `DATA_BACKEND=auto` tries local `wyckoff-quant` first, then falls back to
    `financialdatasets`.
  - `DATA_BACKEND=wyckoff` requires local `wyckoff-quant`.
- Hard Feishu stock-analysis wrapper dependency:
  - `ai-hedge-fund/src/feishu_stock_analysis.py`
  - The module inserts `WYCKOFF_QUANT_PATH` into `sys.path` at import time and
    imports `wyckoff_quant` interfaces directly.

Current imported contract:

- Repo path:
  - `WYCKOFF_QUANT_PATH` can override the local checkout.
  - Default path is `<local-wyckoff-quant-path>`.
- Python package:
  - `wyckoff_quant` remains importable from the repo root.
- Market data:
  - `wyckoff_quant.data.eastmoney_provider.EastmoneyProvider`
  - `EastmoneyProvider.get_daily_kline(symbol, days=...)`
  - Returns a list of dict rows with at least:
    `date`, `open`, `close`, `high`, `low`, `volume`.
- Symbol normalization:
  - `wyckoff_quant.data.a_share_quote_provider.normalize_a_share_symbol(ticker)`
  - Current caller expects it to be three-value unpackable, with the third value
    being the normalized symbol.
- Quote provider:
  - `wyckoff_quant.data.a_share_quote_provider.TencentAshareQuoteProvider`
- THS provider:
  - `wyckoff_quant.data.TonghuashunScreenerProvider`
  - `lookup_codes(name)` returns a dict containing `candidates`; candidate rows
    should keep `code`, `symbol`, and `market_label` where available.
- Stock context:
  - `wyckoff_quant.interfaces.ai_stock_context.get_ai_stock_context`
  - Called as `get_ai_stock_context(code, refresh_ui=False, include_probe_result=False)`.
  - Expected payload includes `stock`, `signals`, `latest_news`, and
    `latest_notices` style fields.
- Main selection:
  - `wyckoff_quant.interfaces.ai_main_selection.run_ai_main_selection_command`
  - Used with `action=analyze_single_stock` and agent IDs:
    `wyckoff`, `chan`, `wkfnew`, `chain`.
  - Expected payload includes `stock`, `summary`, `results`.
  - `wyckoff_quant.agents.main_selection_agents.DEFAULT_RUNTIME_ROOT` remains
    importable.

Refactor rule:

- Do not move, rename, or change these public signatures without either a
  compatibility wrapper or a coordinated update in `ai-hedge-fund`.
- Internal implementation can move behind these interfaces.

Suggested external smoke after touching these contracts:

```bash
cd <local-playground-path>/ai-hedge-fund
python -m pytest tests/test_market_data_backend.py
python -m src.feishu_stock_analysis 600519 --resolve-only --json
python -m src.feishu_stock_analysis 600519 --mode multi-agent --json
```

The last command can be slower because it reaches into local agent analysis.

### `douyin-stock-signal-tracker`

Status: real runtime dependency.

Dependency mode:

- Reads the local TDX daily kline cache from `wyckoff-quant`.
- Default path:
  `<local-wyckoff-quant-path>/runtime/market_cache/tdx/kline`
- Config override:
  - `TDX_KLINE_DIR` in `.env`
  - `src/lib/config.mjs` resolves it into `config.tdxKlineDir`.

Current file contract:

- Directory contains six-digit stock code JSON files such as `600000.json`.
- `src/lib/stock-data.mjs` reads files matching `^\d{6}\.json$`.
- Each file contains a top-level `bars` array.
- Each bar should keep at least:
  - `date`
  - `open`
  - `high`
  - `low`
  - `close`
- Optional fields currently tolerated/used by downstream code:
  - `volume`
  - `amount`
- Dates must stay lexicographically comparable in `YYYY-MM-DD` format.

Refactor rule:

- Do not move or reformat the TDX kline cache without leaving a compatible path,
  symlink, export job, or updating `douyin-stock-signal-tracker`.
- If the internal data lake moves to another layout, this cache can become a
  compatibility export. The external project should not be forced to know the
  new internal layout.

Suggested external smoke after touching TDX cache generation:

```bash
cd <local-playground-path>/douyin-stock-signal-tracker
npm run dictionary:build
npm run evaluate
npm test
```

## Installed Local Automation

These are not separate code projects, but they are external operating-system
references to repo paths.

Installed LaunchAgents currently reference the repo:

- `~/Library/LaunchAgents/ai.playground.wyckoff.main-selection-auto.plist`
  - `scripts/run_main_selection_auto.sh`
  - `runtime/logs/main_selection_auto.*.log`
- `~/Library/LaunchAgents/ai.playground.wyckoff.intraday-check.plist`
  - `.venv/bin/python`
  - `scripts/run_intraday_check.py`
  - `runtime/logs/intraday_check.*.log`
- `~/Library/LaunchAgents/ai.playground.wyckoff.weekly-agent-discussion.plist`
  - `scripts/run_weekly_discussion.sh`
  - `runtime/logs/weekly_agent_discussion.*.log`

Refactor rule:

- Script names and repo root paths are part of local automation compatibility.
- If these scripts move, update the installer scripts and reinstall/reload the
  LaunchAgents in the same change.

## Documentation And Workflow References

These references are not runtime code dependencies, but they affect future
handoff and memory ingestion.

### `personal-ai-wiki`

Status: documentation/workflow dependency.

Key references:

- `personal-ai-wiki/scripts/ralph/prd.json`
- `personal-ai-wiki/wiki/projects/wyckoff-quant本地股票工作台.md`
- `personal-ai-wiki/wiki/concepts/Agent类注册表.md`
- `personal-ai-wiki/wiki/concepts/联赛与探索资金池.md`
- `personal-ai-wiki/wiki/concepts/自主学习式Agent演化.md`
- `personal-ai-wiki/wiki/overview.md`
- `personal-ai-wiki/wiki/index.md`
- `personal-ai-wiki/wiki/log.md`

Risk:

- Static wiki pages are low risk.
- Re-running the Ralph ingestion task can read absolute paths under
  `<local-wyckoff-quant-path>/.ai/...`.

Refactor rule:

- If `.ai/project-memory.md`, `.ai/current-focus.md`, or major architecture docs
  move, update the ingestion task or provide a stable compatibility index.

### `ralph`

Status: documentation/example dependency.

Key reference:

- `ralph/README.md` shows:
  `/trigger <local-wyckoff-quant-path>`

Risk:

- Low. No code-level import was found.
- If the repo path changes, update this example.

## Projects With No Runtime Dependency Found

No `wyckoff_quant` import, direct `wyckoff-quant` runtime path, TDX cache path, or
main-selection/paper-trading dependency was found in:

- `xhs-content-ops`
- `claw-code-parity`
- `douyin-creator-tools`
- `kids-word-video-pipeline`
- `android-qa-voice-bot`
- `morning-brief`
- `newsnow`

`morning-brief` and `newsnow` have finance/news sources, but they do not reuse
`wyckoff-quant`.

## Worktrees And Residual Directory

- `wyckoff-quant-codex-add-main-strategies`
- `wyckoff-quant-codex-main-strategy-scan`

These are Git worktrees of the same repository, not external projects. Treat
them as old experiment branches, not as consumers.

`<local-playground-path>/wyckoff_quant` currently contains only a
`.DS_Store` and an empty `agents/` directory. No scanned project referenced it.
It is a residual directory, not a compatibility target.

## Refactor Compatibility Checklist

Before landing a change that touches public surfaces, check the following:

- `wyckoff_quant` remains importable from the repo root.
- The following public modules still import:
  - `wyckoff_quant.data`
  - `wyckoff_quant.data.eastmoney_provider`
  - `wyckoff_quant.data.a_share_quote_provider`
  - `wyckoff_quant.interfaces.ai_stock_context`
  - `wyckoff_quant.interfaces.ai_main_selection`
  - `wyckoff_quant.agents.main_selection_agents`
- `EastmoneyProvider.get_daily_kline(symbol, days=...)` keeps its return shape.
- `normalize_a_share_symbol(ticker)` keeps its three-value unpacking behavior.
- `TonghuashunScreenerProvider.lookup_codes(name)` keeps a `candidates` result.
- `get_ai_stock_context(..., refresh_ui=False, include_probe_result=False)` keeps
  its stable summary payload.
- `run_ai_main_selection_command(action=analyze_single_stock)` keeps
  `stock / summary / results`.
- `DEFAULT_RUNTIME_ROOT` remains importable or is re-exported.
- TDX daily kline compatibility export still exists at
  `runtime/market_cache/tdx/kline/<code>.json`.
- LaunchAgent script paths are either unchanged or reinstalled.

Recommended local regression set before major refactor PRs:

```bash
cd <local-wyckoff-quant-path>
.venv/bin/python -m unittest tests.test_main_selection_contracts tests.test_ai_stock_context tests.test_tdx_day_parser tests.test_download_tdx_daily -v

cd <local-playground-path>/ai-hedge-fund
python -m pytest tests/test_market_data_backend.py

cd <local-playground-path>/douyin-stock-signal-tracker
npm test
```

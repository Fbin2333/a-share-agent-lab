# Continuous Strategy Actor Architecture

Date: 2026-04-30

## Decision

The next architecture target is an event-driven strategy actor system.

The goal is not to rewrite existing strategies. The goal is to keep current
strategy behavior available while adding a continuous runtime where every main
strategy can receive market information during valid trading sessions, submit
auditable trading intent at any time, and expose its decisions to a future web
dashboard.

## Non-Negotiable Constraints

- Existing `selection / review / close_review_prep / close_review / reflection`
  behavior remains compatible.
- Existing public JSON contracts, runtime paths, and OpenClaw helper entry
  points remain compatible during migration.
- Strategy actors never write the paper-trading ledger directly.
- `PaperTradingEngine` remains the only owner of cash, positions, orders, fees,
  T+1 handling, quote freshness checks, and market-session rejection.
- `AgentTradingBridge` or an explicitly reviewed successor execution gate
  remains the only path from strategy intent to paper-trading commands.
- A-share non-trading days, lunch break, after-hours, stale quotes, and
  same-day T+1 violations remain hard rejects.
- Web visibility is built from append-only runtime events and read models, not
  by reading private strategy internals directly.

## Layer Model

```text
Base Layer
  providers, caches, time guard, quote freshness, paper engine, evolution guard

Contract + Config Layer
  typed contracts, schemas, phase names, layer registry, default thresholds

Data Normalization Layer
  THS / Eastmoney / Fuyao / TDX / news -> typed market snapshots

Analysis Fact Layer
  market_regime, market_liquidity, mainline_router,
  intraday_confirmation, symbol_role_classifier, structure_entry

Strategy Actor Layer
  one long-lived actor per main strategy, preserving each strategy's own logic

Agent Decision Layer
  master decision, critique, candidate selection, risk budget, override proposal

Continuous Execution Orchestration Layer
  proposal source collection, readiness/rehearsal composition,
  execution handoff preview, pending-order review, idempotency, mode isolation

Continuous Paper Entry Layer
  isolated continuous-paper state import, history manifest, idempotent paper
  order entry, live execution deferred records

Execution Planning + Gate Layer
  execution_bridge, TradingIntent validation, AgentTradingBridge adapter

Ledger Layer
  PaperTradingEngine owns state.json and order history

Web/API Read Layer
  activity feed, intents, rejections, executions, positions, P&L, proposals

Learning/Governance Layer
  reflection, league, shadow experiments, creative strategies, proposal review
```

## Trading Session Semantics

"Trade at any time" means:

- During valid A-share continuous auction sessions, a strategy actor can submit
  trading intent whenever new information arrives.
- Outside valid execution sessions, actors can still analyze, queue, explain, or
  prepare plans, but the execution gate must reject real fills.
- A strategy's ability to react continuously does not imply permission to
  bypass phase windows, T+1, quote freshness, position limits, or hard risk
  gates.

This keeps autonomy in the strategy layer and conservatism in the execution
layer.

## Event Model

The continuous runtime should be driven by typed events:

- `TimerTick`: scheduled heartbeat, preopen, morning, afternoon, close, night.
- `MarketSnapshotEvent`: quote, price change, volume, breadth, sector movement.
- `OrderbookEvent`: Fuyao trend, order queue, intraday pressure.
- `AnalysisUpdateEvent`: updated seven-layer fact card.
- `NewsEvent`: news, announcement, narrative, macro or ETF update.
- `PositionUpdateEvent`: paper position, P&L, T+1 blocked quantity.
- `RiskStateEvent`: global risk state, market permission, freeze-new flag.
- `UserCommandEvent`: manual request, inspection, override proposal.

Events should be written to an append-only runtime log before derived views are
updated.

## Strategy Actor Contract

Each main strategy gets an actor wrapper:

```python
class StrategyActor:
    agent_id: str

    def on_event(self, event, context) -> list[ActorOutput]:
        ...
```

Actor outputs are not direct trades. They are one of:

- `TradingIntent`
- `Observation`
- `DecisionProposal`
- `DataRequest`
- `ExperimentProposal`

`TradingIntent` should include:

- `intent_id`
- `agent_id`
- `symbol`
- `action`: `buy / sell / reduce / cancel / observe / queue`
- `urgency`
- `confidence`
- `source_event_ids`
- `analysis_refs`
- `public_reason`
- `private_reason_ref`
- `risk_budget`
- `constraints`
- `created_at`

## Preserving Existing Strategy Logic

The first actor implementation should be adapters around existing methods:

- `selection` maps to premarket or session-start ticks.
- `review` maps to timer ticks, market snapshots, and analysis updates.
- `close_review` maps to late-session ticks and market snapshots.
- `intraday_check` maps to position/risk/market drawdown events.
- `reflection` maps to postmarket session-end events.

Existing strategy-specific logic remains inside each strategy. The actor layer
only changes when and how strategy logic is invoked, and how its outputs are
captured.

Examples:

- `wyckoff / chan / wkfnew` keep their current candidate and review logic, then
  emit intents instead of relying only on fixed phase calls.
- `pankou` reacts more naturally to orderbook and intraday pressure events.
- `chain` reacts to narrative and news events while keeping its dynamic
  `next_phase / next_run_at` semantics.
- `zihan` reacts to reversal signal updates and open position profit-taking
  events.
- `nirvana` consumes seven-layer analysis updates as its primary event stream.

## Agent Decision Layer

To increase agent participation without weakening safety, insert a decision
layer between structure analysis and execution planning.

Initial contract:

- `stance`
- `scenario`
- `selected_symbols`
- `rejected_symbols`
- `risk_budget`
- `position_bias`
- `override_reason`
- `confidence`
- `guardrail_violations`
- `proposal_ids`

Migration rule:

- v0 records decisions only and does not affect execution.
- v1 may influence execution intent generation under a feature flag.
- v2 may become a first-class input to `execution_bridge` after golden tests
  and paper-only observation.

## Execution Gate

All `TradingIntent` objects flow through an execution gate before reaching the
existing bridge/engine stack.

The gate must:

- reject non-trading-day execution;
- reject lunch break and after-hours fills;
- reject stale or timestamp-less quotes;
- preserve T+1 sell restrictions;
- preserve same-symbol scale-in rules;
- preserve minimum budget rules;
- preserve queue-board default observe-only behavior;
- record every rejection with a machine-readable reason;
- pass only normalized, white-listed fields to `AgentTradingBridge`.

The ledger remains owned by `PaperTradingEngine`.

## Web/API Read Layer

The future web UI should read from durable runtime views, not from direct Python
objects.

Minimum views:

- strategy status: active, waiting, blocked, error;
- recent events per strategy;
- recent observations and decision summaries;
- submitted intents;
- executed actions;
- rejected intents and rejection reasons;
- current positions, cash, P&L, T+1 blocked quantity;
- shadow experiments, creative strategies, and proposals;
- global risk state and market permission.

Suggested runtime shape:

```text
runtime/strategy_runtime/events/YYYY-MM-DD.jsonl
runtime/strategy_runtime/intents/YYYY-MM-DD.jsonl
runtime/strategy_runtime/executions/YYYY-MM-DD.jsonl
runtime/strategy_runtime/rejections/YYYY-MM-DD.jsonl
runtime/strategy_runtime/read_models/latest_strategy_activity.json
runtime/strategy_runtime/read_models/latest_positions.json
```

## Dashboard Snapshot And Static HTML Contract

Phase 5 adds a read-only dashboard surface over the Web/API read layer. Phase 7
extends that same public surface into the static web operations console: HTML,
web bundle artifacts, and a local HTTP server. The dashboard and web operations
console are inspection views only. They must not become execution paths.

Entry points:

- `MainSelectionDashboardSnapshotBuilder`
- `build_main_selection_dashboard_snapshot()`
- `run_ai_main_selection_dashboard_command(action=build_dashboard_snapshot)`
- `run_ai_main_selection_dashboard_command(action=get_dashboard_snapshot)`
- `run_ai_main_selection_command(action=build_dashboard_snapshot)`
- `run_ai_main_selection_command(action=get_dashboard_snapshot)`
- `wyckoff_quant/scripts/main_selection_dashboard.py`
- `render_main_selection_dashboard_html()`
- `export_main_selection_dashboard_web_bundle()`
- `run_ai_main_selection_dashboard_command(action=export_dashboard_web_bundle)`
- `run_ai_main_selection_command(action=export_dashboard_web_bundle)`
- `create_main_selection_dashboard_http_server()`
- `serve_main_selection_dashboard_console()`
- `wyckoff_quant/scripts/main_selection_dashboard.py --serve`

Phase 7 web operations console contract:

- Static bundle base files are `dashboard.json`, `index.html`, and
  `manifest.json`; the bundle may additionally write static
  `agents/<agent>.html` detail pages generated from the same public snapshot.
  No runtime, cache, ledger, or private agent file may be written as part of
  bundle export.
- Local server endpoints are fixed to `/`, `/index.html`, `/dashboard.json`,
  `/manifest.json`, `/agents/<agent>.html`, `/login`, `/logout`, `/health`,
  `/health.json`, `/status`, and `/status.json`.
  There is no generic file serving, directory listing, runtime browsing, action
  endpoint, or execution endpoint.
- The public data surface is limited to dashboard `health`,
  `activity_timeline`, `scheduler`, `proposals`, `weekly_discussion`,
  `readiness`, `rehearsal`, `intent_rejection_counts`, `agents`, `positions`,
  and `pnl_totals`, plus the bundle/server contract metadata needed to load
  those artifacts.
- The only allowed paper-state contact is the existing public positions context
  helper. Web/API/bundle/server paths must not instantiate `AgentTradingBridge`
  or create a new execution-facing `PaperTradingEngine`; they also must not run
  phase workflows, dispatch proposals, evaluate readiness unless explicit
  public `readiness_*` inputs are supplied, run rehearsal, or mutate ledger
  state. Rehearsal dashboard projection accepts only already-public
  `rehearsal_snapshot` / `rehearsal_snapshot_file` input.
- The web operations console must not run phase workflows or dispatch proposals.
- They must not write append-only streams, bridge actions, paper orders, cash,
  positions, bundle files outside the three public artifacts, or read-model
  cache files. The existing explicit `activity_cache_mode=build_and_save` mode
  remains limited to the dashboard snapshot command/CLI path and is rejected or
  forced non-writing for web bundle export and the local server.
- Any future interactive web feature must continue to operate on the public
  dashboard snapshot/readiness projection unless a separate PRD explicitly adds
  a feature-flagged execution path through `AgentTradingBridge`.

The dashboard command and CLI may accept `trade_date`, `limit`,
`activity_cache_mode`, `position_scope`, `runtime_root`, `state_path`,
`readiness_snapshot` / `readiness_snapshot_file`, explicit public
`readiness_*` dry-run inputs, and `rehearsal_snapshot` /
`rehearsal_snapshot_file`. Those path inputs are operational parameters only;
they must not be echoed in JSON responses, prompt output, or rendered HTML.

The snapshot composes two public sources:

1. `latest_strategy_activity`, built or loaded by
   `MainSelectionStrategyActivityReadModel` from append-only
   `events / intents / rejections`.
2. `build_ai_main_positions_context()`, the existing public positions and P&L
   context.
3. The latest `runtime/shared_notebook/discussions/<date>.json` record,
   compacted into a read-only weekly meeting summary. The dashboard may count
   matching `runtime/agent_skills/*/discussion_memory.json` files for memory
   sync status, but it must not expose raw agent responses, API keys, local
   paths, or private runtime content.

The snapshot builder must not broadly expose or proxy
`runtime/selection_agents/agents/*` private phase result files, agent private
notes, raw snapshots, LLM payloads, or candidate private metadata. The only
exception is the strategy-logic translator sublayer: it may read matching
strategy runtime JSON files in readonly mode, then project a narrow sanitized
summary into `last_decision.strategy_logic`. The rendered Web page and local
server still consume only the public dashboard snapshot and never browse private
runtime directories directly. The dashboard path also must not instantiate
`AgentTradingBridge`, run phase workflows, write append-only streams, write read
models unless the activity command explicitly chose `build_and_save`, or mutate
`PaperTradingEngine` ledgers.

Public snapshot sections:

- `health`: compact activity, scheduler, proposal, position, and P&L counters.
- `activity_timeline`: whitelist fields from public activity records.
- `scheduler`: compact scheduled proposal counts, agent/symbol summaries, and
  public skip reasons.
- `proposals`: compact proposal counts and public candidate summaries.
- `weekly_discussion`: latest meeting date, participant count, memory sync
  count/status, compact consensus/dispute text, and public graduation-watch
  agent ids. This is informational only; it must not trigger the weekly
  discussion job, award capital, mutate agent memory, or promote shadows.
- `readiness`: optional explicit dry-run status/reason counts and compact public
  recent reasons.
- `rehearsal`: optional explicit rehearsal candidate/action/status/reason counts
  and compact public recent gate reasons.
- `intent_rejection_counts`: stream counts and per-agent public counts.
- `agents`: public agent status, public account/P&L totals, optional compact
  `last_operation` summaries limited to `filled_at`, `side`, `symbol`, `name`,
  and `quantity`, and optional `last_decision` translations. `last_decision`
  is the read-model side output of the strategy-logic translation layer. The
  translator may read strategy runtime files in readonly mode to find the
  matching candidate's public summary, deterministic evidence tags derived from
  concise thesis text, risk trigger, entry plan, and risk labels, then emit only
  sanitized `strategy_logic.notes` and path-free
  source refs (`phase` / `trade_date`). It may also include the compact last
  operation, whitelisted local TDX K-line bars (`date/open/high/low/close/volume`),
  derived support/resistance/volume-ratio levels, and short market-evidence
  notes. It must not include raw market payloads, local cache paths, raw field
  names such as `private_thesis` / `private_notes`, raw private thesis text,
  raw orders, order ids, fees, cash mutations, candidate metadata, or unreviewed
  LLM reasoning.
- `positions`: public position rows from the main positions context.
- `pnl_totals`: public account totals from the main positions context.

Forbidden in dashboard JSON, prompt output, HTML, docs examples, and tests:

- `event_id` and path-like event refs;
- `runtime_root`, `state_path`, or local file paths;
- raw phase payloads or raw command records;
- `private_thesis`, `private_notes`, private refs, LLM/private decision
  internals, or candidate `metadata`;
- raw snapshots, raw market payloads, bridge actions, raw paper orders, order
  ids, fees, cash mutations, notes, or positions mutations.

HTML rendering is static-file friendly. `render_main_selection_dashboard_html()`
renders the lightweight index from an already-public dashboard snapshot. The
index includes the formal strategy-card grid and a single recent-operation
detail workspace that switches by strategy-card anchor, showing the selected
agent's latest operation, chart context, and plain-language strategy judgment.
The index may also include a `weekly-discussion` panel derived only from the
public `weekly_discussion` snapshot fields.
`render_main_selection_agent_detail_html()` renders one public
`agents/<agent>.html` detail page with all public operations, a total holdings
summary, and all public holdings for that agent. Both renderers escape dynamic text and use stable
`data-section`, `data-row`, and `data-state` hooks for strategy cards,
`agent-detail`, `agent-chart`, `logic-translation`, `agent-operations`,
`agent-operation-detail`, `agent-position-summary`, `agent-positions`, and
`weekly-discussion`. Empty, stale, and error states must be derived only from
public dashboard fields. The
CLI `--html-out` path must call the index renderer instead of dumping raw
snapshot JSON into a page.

Dashboard web bundle export is also static-file friendly. The bundle action
writes these public artifacts into the chosen output directory:

- `dashboard.json`: the public dashboard snapshot.
- `index.html`: static HTML from `render_main_selection_dashboard_html()`.
- `agents/<agent>.html`: per-strategy static detail pages from
  `render_main_selection_agent_detail_html()`, one per non-shadow public agent.
- `manifest.json`: `main-selection-dashboard-web-bundle/v1` metadata with
  generated time, trade date, snapshot/HTML contract versions, relative file
  names, byte sizes, hashes, and explicit public-only/no-execution flags.

The bundle manifest and API result must not echo the local output directory or
any runtime/state path. Bundle export must not write append-only streams,
intents, rejections, bridge actions, paper orders, cash, positions, or activity
read-model cache files unless the caller separately requested the existing
`activity_cache_mode=build_and_save` behavior.

The local dashboard server is the same read-only surface served over stdlib
`http.server` / `ThreadingHTTPServer`. It exposes only fixed public endpoints:
`/` and `/index.html` for static HTML, `/dashboard.json` for the public snapshot,
`/manifest.json` for the in-memory bundle manifest, `/agents/<agent>.html` for
per-strategy detail pages, `/login` / `/logout` for optional stateless login,
and `/health` / `/health.json` / `/status` / `/status.json` for server status.
Without auth it accepts only `GET` and `HEAD`. With `DashboardAuthConfig`
enabled, `POST` is accepted only for
`/login` and `/logout`; all dashboard, JSON, and manifest endpoints require a
valid session cookie before exposing public dashboard data. Login credentials
must be supplied from environment variables or another private process
environment, never hard-coded into Python, docs, tests, launchd plists, or git.
`WYCKOFF_DASHBOARD_USERS` may carry multiple login pairs as a JSON object or
`user:password,user2:password2`; the legacy single-account
`WYCKOFF_DASHBOARD_USER` plus `WYCKOFF_DASHBOARD_PASSWORD` pair remains
compatible.
The login page is still only an access gate: it must not create runtime state,
write audit streams, trigger bridge execution, or mutate paper ledgers.

The HTML renderer is now the Chinese productized operations console. Visible UI
labels translate public fields into business language such as `市场许可`,
`流动性评分`, `活跃提案`, `总收益（浮动）`, `最近一次操作`, `为什么这样操作`,
`全部操作`, `总持仓`, `全部持仓`, and `风控通过`. It must keep the stable
`data-section`, `data-row`, and `data-state` hooks while avoiding visible raw
field names, event IDs, local paths, raw JSON, private reasoning, or candidate
metadata.
Strategy cards and detail pages are derived from the public `agents`,
`positions`, `activity_timeline`, and `proposals` sections; they must degrade to
Chinese empty states when public quote or chart details are not available.
Strategy cards should stay operator-first: show only current holding summary
and latest public operation summary, not scoring parameters, private reasons,
raw order records, fees, or cash movements.
The visual frame should stay close to a trading workstation: compact top
toolbar, four public overview cards, and a formal strategy-card grid on the
index. The index also carries the selected strategy's recent operation detail
so operators can understand the latest action without leaving the page; the
per-agent page is the drill-down surface for clickable operation history and
full public holdings. Secondary operational tables such as
scheduler batches, proposal batches, readiness reasons,
rehearsal reasons, account summary, all-position ledger rows, and agent account
summary stay available in the public snapshot/API contract but are not rendered
on the primary console surface unless a future Web PRD adds drill-down views.
The page must preserve the same no-execution/read-only constraints.

Server requests reject traversal and unsupported methods with generic public
errors, and the server never serves arbitrary runtime files or echoes
runtime/state paths
even on errors. Server requests rebuild the public dashboard response in memory;
they must not instantiate the bridge, run phase workflows, write
events/intents/rejections, write bundle files, write read-model cache files, or
mutate paper ledgers.

Deployment boundary: a cloud host may be used as a public access entry, but the
Mac remains the data holder. The daily supported deployment pattern is
event-driven static publishing: the Mac exports the public bundle after a
buy/sell order signature changes, rsyncs it to the cloud host, and atomically
promotes `/var/www/wyckoff-quant-console/current`. The cloud host serves only
the synced public bundle through a small authenticated static server plus Nginx.
`runtime/`, paper state, TDX cache, private strategy runtime, and future live
records must not be copied to the cloud entry. The old SSH reverse tunnel path
remains a debug fallback only, because every browser request would otherwise
hit the Mac. Without HTTPS the login page is only an access gate, not transport
security; production use should add a domain and HTTPS reverse proxy.

## Continuous Execution Readiness Dry-Run Contract

Phase 6 adds a dry-run readiness surface for public continuous-execution
proposal candidates. Readiness answers whether a candidate looks executable,
queued, blocked, or skipped before any execution bridge is involved. It does
not authorize execution.

Entry points:

- `ContinuousExecutionReadinessEvaluator`
- `build_continuous_execution_readiness_snapshot()`
- `run_ai_main_selection_readiness_command(action=build_continuous_execution_readiness)`
- `run_ai_main_selection_command(action=build_continuous_execution_readiness)`
- `wyckoff_quant/scripts/main_selection.py --payload ...`

Inputs are public-only:

- `phase_payload`: a public `continuous_execution` phase payload or compatible
  public phase-like payload that can be adapted into proposal requests.
- `proposal_requests`: one or more `ContinuousExecutionProposalRequest`
  payloads or mappings.
- `account_context`: optional public account state, such as cash and positions,
  supplied by the caller. Readiness must not read the paper ledger itself.
- `trade_date`, `generated_at`, and `now`: optional public timing inputs.
  Path-like or private-looking timing values must be dropped and replaced by the
  normalized dry-run clock, not echoed.

The readiness command accepts inline JSON or file inputs for phase payloads,
proposal requests, and account context. The compatibility
`run_ai_main_selection_command` branch must route this action before
`AgentRuntimeStore` construction so a dry run does not create runtime
directories.

Output fields are whitelisted public fields:

- `interface_version`;
- `mode=dry_run_readiness`;
- `phase=continuous_execution`;
- `trade_date` and `generated_at`;
- `market.trade_day` and `market.trading_session`;
- `account_context_evaluated`;
- `candidate_count`;
- `status_counts`;
- `reason_counts`;
- `items`.

Each item may include only compact public candidate and decision fields:
`request_index`, `candidate_index`, `agent_id`, `agent_name`, `request_source`,
`source_status`, `symbol`, `code`, `name`, `rank`, `score`, `confidence`,
`entry_plan`, `suggested_position_pct`, `risk_level`, `public_summary`,
`experimental`, `review_required`, `status`, `reason_code`, `reason`,
`account_context_evaluated`, and public estimates such as `estimated_budget`,
`minimum_budget`, `has_position`, or `scale_in_allowed`. It must not include
candidate `metadata`, raw candidate objects, raw phase payloads, event ids,
local paths, private refs, private notes, private thesis, raw snapshots,
LLM/private decision internals, `runtime_root`, or `state_path`. Status and
reason count values must be numeric; non-numeric count values are dropped rather
than echoed.

Stable readiness statuses:

- `executable`: candidate passes dry-run guards.
- `queued`: candidate is otherwise valid but the market is not currently
  tradable.
- `blocked`: candidate/account guard prevents execution.
- `skipped`: malformed or invalid public input cannot be evaluated as a
  candidate.

Stable public reason codes:

- `ready`;
- `non_trade_day`;
- `non_trading_session`;
- `unsupported_entry_plan`;
- `missing_symbol`;
- `existing_position_without_scale_in`;
- `no_position_to_sell`;
- `no_sellable_position`;
- `missing_account_context`;
- `invalid_status`;
- `budget_below_minimum`;
- `invalid_candidate`.

Readiness may use supplied public account context to detect existing positions,
sell-without-position, public sellable quantity/T+1 blocking, scale-in
eligibility, cash, and minimum buy budget. When no public account context is
supplied, it must not instantiate or query `PaperTradingEngine`.
Account-dependent buy/sell candidates can only be queued with
`missing_account_context`, never marked `executable`, until public account state
is supplied.

Dashboard projection is optional and explicit. The dashboard may project an
already-public readiness snapshot into:

- `readiness.status_counts`;
- `readiness.reason_counts`;
- `readiness.recent_reasons`.

The dashboard must not run readiness by default. It may only run the dry-run
evaluator when explicit public `readiness_*` inputs are provided. The result
must still be reduced to public dashboard fields before JSON, prompt, or HTML
output, and dashboard readiness projection must not be combined with
`activity_cache_mode=build_and_save`.

Forbidden side effects for readiness evaluator/command paths:

- instantiate `AgentTradingBridge`;
- instantiate `PaperTradingEngine`;
- instantiate `MainSelectionRuntimeEventRepository`;
- read or write `events / intents / rejections`;
- write bridge actions, paper orders, cash, positions, dashboard cache files, or
  agent private runtime files.

Dashboard readiness projection may still perform the normal public dashboard
reads: public latest strategy activity and public positions/P&L context. It must
not add readiness-specific writes, execution bridge calls, paper ledger writes,
or cache writes.

Readiness does not mean "buy", "sell", or "authorized to trade". The only
explicit continuous execution path remains:

```python
AgentTradingBridge(enable_continuous_execution=True)
```

That path is still paper-only and must pass the bridge and ledger guards.
Readiness is only a public preflight read surface over public proposals.

## Continuous Execution Rehearsal Report Contract

Phase 8 adds an agents-layer rehearsal report over the public readiness
contract. Rehearsal is an operator-facing summary of what the continuous
execution gate would likely execute, queue, block, or skip if an explicit
execution path were later authorized. It is not execution authorization.

Entry points:

- `ContinuousExecutionRehearsalReporter`
- `build_continuous_execution_rehearsal_report()`
- `run_ai_main_selection_rehearsal_command(action=build_continuous_execution_rehearsal)`
- `run_ai_main_selection_command(action=build_continuous_execution_rehearsal)`
- `wyckoff_quant/scripts/main_selection.py --payload ...`

Inputs are the same public-only inputs as readiness:

- `phase_payload`: a public `continuous_execution` phase payload or compatible
  phase-like payload.
- `proposal_requests`: one or more public continuous proposal requests.
- `readiness_snapshot`: an already-public readiness dry-run snapshot. The
  command may project this directly into a rehearsal report instead of
  recomputing readiness.
- `account_context`: optional public account context supplied by the caller.
- `trade_date`, `generated_at`, and `now`: optional public timing inputs.

The rehearsal command accepts inline JSON or file inputs for phase payloads,
proposal requests, readiness snapshots, and account context. A supplied
`readiness_snapshot` is mutually exclusive with raw `phase_payload`,
`proposal_requests`, and `account_context` inputs so the report has a single
source of truth. The compatibility `run_ai_main_selection_command` branch must
route rehearsal actions before `AgentRuntimeStore` construction, matching the
readiness pre-store path and preventing read-only rehearsal from creating
runtime directories.

Output fields are whitelisted public fields:

- `interface_version=main-selection-continuous-execution-rehearsal/v1`;
- `mode=dry_run_rehearsal`;
- `phase=continuous_execution`;
- `trade_date` and `generated_at`;
- `contract`, including the readiness interface version, `public_only`,
  `dry_run_only`, and `execution_authorized=false`;
- `market.trade_day`, `market.trading_session`, and `market.session_state`;
- `overall_status`;
- `account_context_evaluated`;
- `candidate_counts`;
- `action_counts`;
- `status_counts`;
- `reason_counts`;
- `item_summaries`.

The API/CLI command wraps the report in
`main-selection-continuous-execution-rehearsal-command/v1`, exposes the compact
counts and `prompt_context`, and must not echo local input file paths,
`runtime_root`, `state_path`, raw payloads, event ids, candidate metadata,
private notes, private thesis, or raw snapshots in JSON errors or prompt
output.

Each `item_summaries` entry is a compact public projection of the readiness
item: agent/source labels, candidate symbol/name/action, score/confidence,
public summary, status, reason code, reason, public budget estimates, public
position flags, and whether caller-supplied account context was evaluated.
Rehearsal must not echo raw readiness inputs, raw phase payloads, candidate
metadata, event ids, local paths, private refs, private notes, private thesis,
raw snapshots, runtime/state paths, or LLM/private decision internals.

Forbidden side effects for rehearsal service paths:

- instantiate `AgentTradingBridge`;
- instantiate `PaperTradingEngine`;
- instantiate `MainSelectionRuntimeEventRepository`;
- read or write `events / intents / rejections`;
- write bridge actions, paper orders, cash, positions, read-model cache files,
  dashboard bundle files, or agent private runtime files.

Rehearsal is separate from readiness authorization and from the explicit
continuous execution path. `overall_status=would_execute_if_authorized` means
only that public dry-run checks found executable-looking candidates; it does not
mean buy, sell, permission to trade, or feature-flagged execution.

Dashboard projection for rehearsal is optional and explicit. The dashboard may
project an already-public rehearsal report or command result supplied as
`rehearsal_snapshot` / `rehearsal_snapshot_file` into:

- `rehearsal.overall_status`;
- `rehearsal.candidate_counts`;
- `rehearsal.action_counts`;
- `rehearsal.status_counts`;
- `rehearsal.reason_counts`;
- `rehearsal.recent_reasons`.

The dashboard must not run rehearsal from raw phase/proposal/account inputs and
must not call `build_continuous_execution_rehearsal_report()` by default. A
supplied rehearsal report is reduced again to count maps and compact public
recent item reasons before JSON, prompt, HTML, bundle, or server output. It must
not expose raw `item_summaries`, raw readiness snapshots, candidate metadata,
runtime/state paths, event ids, private thesis/notes, or raw snapshots. Dashboard
rehearsal projection must not be combined with
`activity_cache_mode=build_and_save`; bundle export rejects write-capable cache
modes and the local server forces non-writing activity builds.

Phase 8 handoff rules for later continuous execution work:

- Treat rehearsal as a public dry-run/preflight report only. Do not reuse
  `overall_status`, `status_counts`, or `reason_counts` as trade permission.
- Any real or paper continuous execution feature must be introduced by a new
  PRD, guarded by an explicit feature flag, and routed through
  `AgentTradingBridge(enable_continuous_execution=True)` plus the existing
  bridge and `PaperTradingEngine` guards.
- Keep the rehearsal, readiness, and dashboard API/CLI/HTML/bundle/server paths
  read-only. They may inspect supplied public inputs and public dashboard
  sources, but they must not create runtime streams, bridge actions, paper
  orders, cash, positions, dashboard cache files, or private agent files.
- Contract changes for rehearsal handoff should update this section,
  `AGENTS.md`, `.ai/project-memory.md`, `.ai/current-focus.md`,
  `.ai/command-cheatsheet.md`, and focused contract assertions before any
  feature-flagged execution work starts.

## Continuous Execution Orchestration Contract

Phase 9 adds a continuous execution orchestration layer. Its job is to compose
public proposal sources, readiness dry-run, rehearsal reporting, and an explicit
execution handoff preview. It is not an order router, not a dashboard surface,
and not permission to trade.

Entry points:

- `ContinuousExecutionOrchestrator`
- `build_continuous_execution_orchestration_result()`
- `run_ai_main_selection_continuous_orchestration_command(action=orchestrate_continuous_execution)`
- `run_ai_main_selection_command(action=orchestrate_continuous_execution)`
- `wyckoff_quant/scripts/main_selection.py --payload ...`

The compatibility command must route orchestration actions before `AgentRuntimeStore` construction,
like readiness and rehearsal. A dry-run
orchestration request must not create runtime directories.

Inputs are public-only:

- `phase_payload` / `phase_payloads`: public `continuous_execution` phase
  payloads.
- `execution_bridge_phase_result` / `execution_bridge_phase_results`: public
  `execution-bridge-phase-result/v0`-compatible phase results.
- `proposal_request` / `proposal_requests`: explicit public proposal request
  payloads.
- `actor_event` / `actor_events`: optional public event context. Phase 9 only
  records that context at the contract boundary; it does not write event
  streams from orchestration.
- `account_context`: optional caller-supplied public account context.
- `mode`, `request_source`, `proposal_status`, `trade_date`, `generated_at`,
  `now`, and `enable_continuous_execution`.

Output fields are whitelisted public fields:

- `interface_version=main-selection-continuous-execution-orchestration/v1`;
- `mode`, with default `mode=dry_run_only`;
- `phase=continuous_execution`;
- `contract`, including readiness, rehearsal, and handoff interface versions;
- `side_effect_policy`;
- `source_summary`, including sanitized actor event counts/types/sources when
  supplied;
- `readiness_snapshot`;
- `rehearsal_report`;
- `execution_handoff`;
- compact `status_counts` and top-level `execution_authorized=false`.

The handoff contract is
`main-selection-continuous-execution-handoff/v1`. In Phase 9 it is a preview
only: every default handoff returns `execution_authorized=false`. Handoff fields
include mode, target mode, reason code, executable candidate refs, idempotency
requirements, pending order review policy, `entry_isolation`, and kill-switch
levels.

Mode semantics:

- `dry_run_only`: read-only orchestration; no events, no bridge, no ledger.
- `audit_only`: reserved for a later event-audit writer. The Phase 9
  no-side-effect service still writes nothing.
- `shadow`: reserved for future shadow decision tracking. Phase 9 writes
  nothing and does not trade.
- `replay`: reserved for deterministic replay of supplied public inputs. Phase
  9 writes nothing and does not trade.
- `paper_execute`: future simulated trading entry. It is blocked unless a later
  PRD supplies an explicit paper executor and feature flag.
- `live_execute`: future real broker entry. It is blocked unless a later PRD
  supplies an explicit live executor, feature flag, venue adapter, and kill
  switches.

Current Phase 9 side-effect matrix:

| Surface | Events | Intents | Rejections | Bridge | Paper ledger | Live broker | Read models/dashboard cache |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `dry_run_only` | no | no | no | no | no | no | no |
| `audit_only` | no in Phase 9 | no | no | no | no | no | no |
| `shadow` | no in Phase 9 | no | no | no | no | no | no |
| `replay` | no | no | no | no | no | no | no |
| `paper_execute` | blocked | no | no | no | no | no | no |
| `live_execute` | blocked | no | no | no | no | no | no |

Forbidden side effects for Phase 9 orchestration service paths:

- must not instantiate `AgentTradingBridge`;
- must not instantiate `PaperTradingEngine`;
- must not instantiate `MainSelectionRuntimeEventRepository`;
- must not write `events / intents / rejections`;
- must not write bridge actions, paper orders, cash, positions, read models,
  dashboard cache files, bundle files, or agent runtime files;
- must not call a live broker or venue adapter.

Paper and live entries are isolated. Do not add `live=True` or a broker flag to
`PaperTradingEngine`. Future simulated execution should use a paper executor
that delegates through the existing bridge/ledger guards; future live execution
should use a separate venue/order-router adapter with separate state,
idempotency, and kill-switch checks.

Phase 9 handoff exposes `entry_isolation.paper_entry` and
`entry_isolation.live_entry` as `not_configured` placeholders. The paper entry
names a future `paper_executor`; the live entry names a future
`live_venue_executor`. The public contract records `shared_state=false`,
`shares_live_broker_state=false`, and `shares_paper_ledger_state=false` so later
work cannot accidentally route live broker actions through the paper ledger or
paper simulation through a live venue.

Pending-order handling belongs to the orchestration/order-router contract, not
the current paper ledger. Before any future order submission, the active-order
scope must at least include `account_id + agent_id + symbol + side`. The
`pending_order_review` contract reserves `keep`, `replace`, `cancel`, and `suppress_duplicate`
decisions with a bounded review count. This prevents a new
signal from being hidden by a coarse cooldown while still avoiding duplicate
orders for the same active intent.

Idempotency must exist before execution. The `idempotency` contract records the
required scope fields: `mode`, `account_id`, `agent_id`, `symbol`, `side`,
`entry_plan`, `source_decision_ref`, `decision_revision`, `trade_date`, and
`time_bucket`. Phase 9 may emit a public `idempotency_key_preview`, but that is
not an exchange order id and is not sufficient for real execution. The Phase 9
preview is explicitly marked `preview_scope_complete=false` and each candidate
ref marks `idempotency_key_preview_status=scope_incomplete_not_order_key` until
a future executor supplies `account_id`, `source_decision_ref`,
`decision_revision`, and `time_bucket`.

Kill switches are four levels: `global`, `mode`, `account_agent`, and `symbol_order`.
Future execution modes must evaluate these before handoff to a
paper executor or live venue. The reason for four levels is operational:
disable everything, disable only paper/live mode, disable a single account or
agent, or block one symbol/order scope without freezing all other strategy
analysis.

Web/dashboard work is out of scope for Phase 9. The orchestration contract only
prepares public interfaces that later UI work can consume according to the
user's separate web plan. Do not add dashboard sections, HTML, bundles, or
server endpoints from this phase unless a later PRD explicitly asks for them.

The orchestration layer still preserves all existing strategy and trading
behavior. The old five-stage phase workflow, proposal dispatch, scheduler,
readiness, rehearsal, dashboard, bridge, paper ledger, and LaunchAgent entry
points must behave as before.

## Continuous Paper Migration And Execution Contract

Phase 10 starts the main-strategy migration into a new continuous-paper runtime
without replacing the old five-stage project. The migration is additive:
existing `run_phase`, `run_auto`, `analyze_single_stock`, LaunchAgents, old
paper state, and public import paths remain compatible.

Entry points:

- `build_main_strategy_actor_manifest()`
- `build_continuous_paper_state_from_legacy()`
- `build_continuous_paper_migration_plan()`
- `build_historical_data_manifest()`
- `build_deferred_live_execution_record()`
- `create_legacy_project_archive()`
- `ContinuousPaperExecutionEntry`
- `run_ai_main_selection_continuous_paper_command(action=migrate_continuous_paper_state)`
- `run_ai_main_selection_command(action=migrate_continuous_paper_state)`
- `run_ai_main_selection_command(action=execute_continuous_paper_order)`
- `run_ai_main_selection_command(action=create_legacy_project_archive)`

The compatibility command must route continuous-paper actions before
`AgentRuntimeStore` construction. Planning and migration commands are allowed to
read the legacy paper state and TDX kline cache, but they must not mutate
`runtime/paper_trading/state.json` or old main-selection runtime files.

Main-strategy actor manifest:

- includes every formal main strategy from `AGENT_REGISTRY`;
- maps each `agent_id` to the same `continuous_paper_account_id`;
- records legacy account aliases such as `formal_recommendation` and
  `sentiment_selection` so old paper accounts migrate into canonical ids;
- keeps `continuous_actor_status=legacy_logic_adapter`;
- sets `legacy_phase_fallback_enabled=true`;
- sets `preserves_legacy_trading_logic=true`;
- records `live_execution_status=record_only`.

The migration state uses `store_version=continuous-paper-trading-store/v1` and
is written to an isolated state path such as
`runtime/continuous_paper_trading/state.json`. It imports existing formal main
strategy accounts from the old paper ledger, initializes missing formal accounts
with empty 100k paper accounts. It skips shadow/experimental legacy accounts by
default, and skipped shadow accounts are recorded by id but not renamed, merged,
or deleted. If a legacy canonical id is missing but a registered legacy alias is
present, migration imports that alias into the canonical account id rather than
initializing an empty account.

Historical data loading is represented as a path-free manifest, not by copying
millions of bars into the ledger. `build_historical_data_manifest()` scans the
existing `runtime/market_cache/tdx/kline/<code>.json` cache, records
`source_type=tdx_kline_cache`, `schema=tdx-kline-bars/v1`, symbol count, bar
count, date range, and sample symbols. The manifest sets
`storage_mode=referenced_cache_manifest` and `bars_copied_into_ledger=false`.
This lets the new runtime know which historical data is available while keeping
the cross-project TDX cache contract unchanged.

If a caller explicitly disables the history scan, the manifest must report
`status=disabled` rather than pretending the cache is missing. The real
continuous-paper migration should scan the existing TDX cache once and persist
the resulting manifest in the new state.

`ContinuousPaperExecutionEntry` is the isolated paper entry for later continuous
execution. It does not instantiate `AgentTradingBridge`, does not run notifier,
league, reflection, scheduler, or old phase bridge actions, and does not write
old `events / intents / rejections`. It only converts an explicitly authorized
paper order request into `PaperTradingEngine.handle_command()` on the isolated
continuous-paper state. `PaperTradingEngine` remains the owner of cash,
positions, fees, T+1, quote freshness, market-session rejection, and order
history.

Continuous paper order requests must carry the idempotency scope:
`account_id`, `agent_id`, `symbol`, `side`, `entry_plan`,
`source_decision_ref`, `decision_revision`, `trade_date`, and `time_bucket`.
Missing scope blocks the order with `idempotency_scope_incomplete`. Replaying
the same scope returns `idempotency_duplicate` and must not create a second
paper order. The uniqueness key is a digest of the normalized scope; a caller
provided `idempotency_key` is only recorded as a client reference and cannot
override scope uniqueness. The idempotency store is protected by a cross-process
file lock and records a reservation before the paper ledger call, so concurrent
same-scope calls serialize and cannot create two paper orders. A different
`decision_revision` or `time_bucket` can later enter pending-order review.

`entry_plan=cancel` is not a sell order in this entry. It is blocked with
`cancel_not_supported_in_paper_entry` until a future pending-order cancel
contract exists. Unsupported entry plans are blocked with `unsupported_entry_plan`.
Public command state paths must point at an isolated
`continuous_paper_trading/state.json`; commands must reject legacy
`paper_trading/state.json` and other non-continuous-paper targets.

Live execution remains record-only in Phase 10. The live record must keep:

- `live_execution_enabled=false`;
- `execution_authorized=false`;
- `broker_adapter=none`;
- `live_state_path=not_created`;
- `paper_live_shared_state=false`;
- `required_future_prd=continuous-live-execution-entry`;
- `required_feature_flag=enable_live_execution`;
- `kill_switch_required=true`;
- activation blockers for missing reviewed live executor, broker adapter,
  user approval, account mapping, kill-switch enforcement, and full order
  idempotency.

Legacy project archive is non-destructive. Use `create_legacy_project_archive()`
or an external backup/tar workflow to produce a snapshot; do not move or delete
the repository, runtime cache, LaunchAgent scripts, or old paper state as part
of this migration. The old project can be marked frozen/archived in `.ai` and
Ralph after the continuous-paper state and history manifest are created.
Archive command results must be path-free summaries, and the default backup
target should be outside the repository workspace backup folder unless the
operator passes an explicit `backup_root`. Archive creation must skip common
sensitive files such as `.env*`, `secrets/`, private keys, PEM/P12/PFX files,
token files, `.ssh/`, `.aws/`, and `.git/config`, even when runtime and `.git`
are included.

Web/dashboard remains out of scope for this phase. Later UI work should consume
the public read models and continuous-paper summaries according to the user's
separate web plan.

## Observation-Only Proposal Contracts

The current continuous proposal path is an audit and read-model path. It records
what an actor could consider next, but it is not execution authorization.

Flow:

1. A public legacy phase payload, seven-layer execution bridge `phase_result`
   dict, manual candidate batch, or typed `ContinuousExecutionProposalRequest`
   provides explicit public candidates.
2. A typed actor event (`TimerTick`, `AnalysisUpdateEvent`, or
   `MarketSnapshotEvent`) provides the external trigger and timestamp.
3. `build_continuous_execution_proposal_requests_from_phase_payload()` adapts
   public phase-like payloads into `ContinuousExecutionProposalRequest`.
   `build_continuous_execution_proposal_requests_from_execution_bridge_phase_result()`
   is the explicit alias for seven-layer execution bridge `phase_result`
   output; it is still observation-only and only returns request objects.
4. `ContinuousExecutionProposalDispatcher.dispatch_event()` writes
   `continuous_execution_proposal_recorded` records to append-only `events`.
5. `run_ai_main_selection_command(action=schedule_continuous_execution_proposals)`
   may append one compact `continuous_execution_scheduler_activity_recorded`
   summary event for the batch. This summary contains counts, public proposal
   event refs, source labels, and public skip reasons only.
6. `MainSelectionStrategyActivityReadModel` projects proposal and scheduler
   summaries from
   `events / intents / rejections` into `latest_strategy_activity`.

Default side effects:

- allowed: append-only `events`;
- forbidden: `intents`, `rejections`, bridge actions, paper orders, cash,
  positions, or private runtime reads.

Invalid batches must not abort the whole dispatch. Missing `agent_id`, malformed
candidate lists, or candidates that cannot be normalized go to `skipped` with a
machine-readable `reason_code`.

### Public Request Shape

`ContinuousExecutionProposalRequest` is the dispatcher input contract:

```python
ContinuousExecutionProposalRequest(
    agent_id="nirvana",
    agent_name="Nirvana Strategy",
    candidates=(public_candidate,),
    public_summary="public summary",
    status="preview",
    source="execution_bridge_phase_result",
)
```

`to_dispatch_payload()` emits only public candidate fields. Candidate input may
be `AgentCandidate` or a mapping that can be normalized by `AgentCandidate`.

### Legacy Adapter Rules

The public phase adapter accepts existing public phase payloads and the
seven-layer execution bridge `phase_result` output because both expose the same
essential public shape:

```json
{
  "phase": "review",
  "trade_date": "2026-04-30",
  "generated_at": "2026-04-30T10:00:00+08:00",
  "results": [
    {
      "agent_id": "nirvana",
      "agent_name": "Nirvana Strategy",
      "status": "ok",
      "public_summary": "public summary",
      "candidates": []
    }
  ]
}
```

For each valid `results[]` item the adapter creates one
`ContinuousExecutionProposalRequest`. It skips results without `agent_id` or
without list-like `candidates`. The request `source` should identify provenance,
for example `public_phase_payload`, `execution_bridge_phase_result`, or
`manual_candidate_batch`.

The execution bridge helper is intentionally a thin wrapper around the public
phase adapter. It does not import or instantiate `AgentTradingBridge` or
`PaperTradingEngine`; callers that want real simulated execution must still use
the existing explicit execution bridge path.

### Dispatch Command

The stable blackbox command is:

```json
{
  "action": "dispatch_continuous_execution_proposals",
  "phase_payload_file": "/tmp/public-phase-payload.json",
  "event_payload_file": "/tmp/actor-event.json",
  "request_source": "execution_bridge_phase_result",
  "proposal_status": "preview"
}
```

Inline `phase_payload` / `event_payload` are also accepted. File fields are
preferred for large seven-layer or legacy phase payloads. The command returns
the dispatcher result plus:

- `command_interface_version`;
- `action`;
- `request_count`;
- compact `prompt_context`.

The prompt output must stay public: it reports counts and skipped batches, not
private candidate content or raw snapshots.

### Scheduler Preview Command

The scheduler preview command is the web/API-oriented orchestration surface:

```json
{
  "action": "schedule_continuous_execution_proposals",
  "trade_date": "2026-04-30",
  "event_payload_file": "/tmp/actor-event.json",
  "phase_payload_file": "/tmp/public-phase-payload.json",
  "phase_result_file": "/tmp/execution-bridge-phase-result.json",
  "request_source": "manual_scheduler_preview",
  "proposal_status": "preview"
}
```

It accepts inline or file-based actor events, public phase payloads, and
seven-layer execution bridge `phase_result` payloads. It returns only compact
counts, proposal `event_refs` without event IDs, and public `skipped` summaries.
It must not return raw scheduler `records`, `dispatches`, `event_ids`, raw phase
payloads, or private candidate/event fields.

The command also persists a compact
`continuous_execution_scheduler_activity_recorded` event when `trade_date` is
known. This event is still an append-only public activity record, not a trade
intent and not execution authorization. A skipped or empty scheduler batch may
still write this summary event so the web activity stream can explain what was
attempted. It may include:

- `source=continuous_execution_scheduler`;
- `request_source`, `phase_payload_source`, and `execution_bridge_source`;
- `scheduled_count`, `dispatch_count`, `proposal_count`, and `skipped_count`;
- public proposal `event_refs` without event IDs;
- public `agent_ids` and `symbols`;
- public `skip_summary` / `skip_reason_counts`.

Proposal, scheduler, direct preview, and actor-event source fields are public
labels, not file paths. Source labels that look like private runtime refs,
raw/snapshot refs, JSON files, or private paths are replaced by default public
labels before they are returned or written. This applies to the direct
dispatcher command, `PassiveStrategyActorAdapter.preview_continuous_execution()`,
`StrategyActorEvent.to_event_payload()`, and the exported
`ContinuousExecutionProposalScheduler` service.

Actor-event ids and refs are public audit ids/refs only. Absolute local paths,
URI-like values, Windows drive paths, private runtime refs, and agent-private
refs are stripped before event payloads are written; stable project-relative
public refs such as `runtime/read_models/...` may be retained. The read model
also re-sanitizes source fields, public text fields, count fields, scheduler
skip counts, and scheduler ref summaries at projection time so legacy or
malformed event payloads cannot leak private paths into Web/API activity output.

### Event And Read-Model Fields

`continuous_execution_proposal_recorded` event payloads include public audit
fields:

- `proposal_interface_version`;
- `observation_type`;
- `trade_date`;
- `generated_at`;
- `agent_id`;
- `agent_name`;
- `phase=continuous_execution`;
- `status`;
- `summary` / `public_summary`;
- `candidate_count`;
- `actionable_candidate_count`;
- `request_source`;
- public `phase_payload`.

`latest_strategy_activity` may additionally project:

- `request_source`;
- `proposal_candidate_count`;
- `proposal_actionable_candidate_count`;
- `proposal_candidate_summary`.

For `continuous_execution_scheduler_activity_recorded`,
`latest_strategy_activity` may project:

- `activity_kind=continuous_execution_scheduler`;
- `scheduler_mode`;
- `scheduler_request_source`;
- `phase_payload_source`;
- `execution_bridge_source`;
- `scheduled_count`, `dispatch_count`, `proposal_count`, and `skipped_count`;
- `scheduler_event_refs`;
- `scheduler_agent_ids`;
- `scheduler_symbols`;
- `scheduler_skip_summary` and `scheduler_skip_reason_counts`.

`event_refs` and `scheduler_event_refs` are compact public descriptors
(`agent_id`, `symbol`, `status`, counts, and source labels). They must not carry
event IDs or source event IDs in public API, prompt, dashboard, bundle, or server
output.

`proposal_candidate_summary` is a whitelist of primitive public fields only:
`rank`, `symbol`, `code`, `name`, `score`, `confidence`, `entry_plan`,
`suggested_position_pct`, `risk_level`, `public_summary`, `experimental`, and
`review_required`.

### Public/Private Boundary

Proposal events, read models, CLI output, docs examples, and tests must not
include:

- `private_thesis`;
- `private_notes`;
- raw snapshots such as `raw_snapshot`, `raw_live_snapshot`, or
  `raw_market_snapshot`;
- candidate `metadata`;
- nested `phase_payload` private fields;
- LLM/private decision internals such as chain analysis or intel decisions.

Public summaries can explain the action at an audit level. Private reasoning
belongs in private runtime files or private refs, not in append-only public
streams.

### Execution Boundary

Proposal dispatch is not an execution gate. It does not mean "buy", "sell", or
"authorized to trade".

The only explicit continuous execution path remains:

```python
AgentTradingBridge(enable_continuous_execution=True)
```

Even on that path, execution is paper-only and must pass the existing bridge and
`PaperTradingEngine` guards for trading day, session time, quote freshness,
budget, position limits, and T+1 semantics. With the default bridge setting,
`continuous_execution` remains disabled and proposal dispatch stays
observation-only.

## Migration Plan

### Phase 0: Contract Lock

- Add characterization tests for current public JSON and bridge behavior.
- Add golden traces for `execution_bridge -> phase_result -> bridge commands`.
- Add paper ledger snapshots with fixed quotes and fixed time.

No behavior change.

### Phase 1: Contracts And Runtime Events

- Add `contracts/` for phase, candidate, intent, layer status, event, and
  decision objects.
- Add append-only event/intents/rejections repositories.
- Existing phase workflow writes events in parallel.

No execution behavior change.

### Phase 2: Passive Strategy Actors

- Add actor adapters for current main strategies.
- Actors consume events and emit observations/intents in passive mode.
- Intents are logged but not executed.

No trading behavior change.

### Phase 3: Paper-Only Continuous Execution

- Historical migration target only. Phase 8 supersedes any direct enablement
  interpretation of this step.
- Any future paper-only or real continuous execution work must start from a new
  PRD, use an explicit feature flag, and route through
  `AgentTradingBridge(enable_continuous_execution=True)` plus the existing
  bridge and `PaperTradingEngine` guards.
- Rehearsal, readiness, dashboard, HTML, bundle, and server paths remain
  read-only inspection surfaces until that separate PRD explicitly changes the
  execution path.
- Proposal dispatch and scheduler preview remain observation-only audit
  surfaces. They may append public proposal/scheduler summary events to the
  append-only event stream, but must not create intents, rejections, bridge
  actions, paper orders, cash, positions, dashboard cache files, private agent
  files, or trade permission.

No trading behavior changes under the Phase 8 rehearsal/readiness/dashboard
work.

### Phase 4: Broader Strategy Rollout

- Enable actors strategy by strategy.
- Preserve old phase workflow as fallback.
- Compare actor decisions with old phase outputs.

### Phase 5: Web Dashboard

- Build read API and dashboard from runtime read models plus public positions
  context.
- Show activity, scheduler/proposal summaries, intent/rejection counts,
  position, and P&L state.
- Keep the dashboard read-only: no bridge instantiation, no phase execution, no
  paper-ledger mutation, and no private runtime reads.

## Verification Matrix

Required before enabling execution:

- `tests.test_paper_trading`
- `tests.test_agent_trading_bridge`
- `tests.test_master_strategy_auto`
- `tests.test_ai_execution_bridge`
- `tests.test_execution_bridge_engine`
- new actor passive-mode golden tests
- new event repository and read-model tests
- full `python -m unittest discover -s tests -v`

## Architecture Summary

The correct direction is:

```text
more strategy autonomy
+ harder execution gates
+ append-only audit trail
+ web-visible decisions
+ unchanged ledger ownership
```

This preserves current strategy logic while allowing every main strategy to
become a continuous trading actor.

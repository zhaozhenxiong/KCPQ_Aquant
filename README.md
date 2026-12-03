# KCPQ

KCPQ is a local-first, self-hosted China A-share and US-equity quantitative research platform derived from [QuantDinger](https://github.com/OpenByteInc/QuantDinger). It retains the upstream Flask/PostgreSQL/Redis/Kafka services, Strategy API V2, Vue desktop application, mobile application, Human API, Agent Gateway, and MCP interfaces. The supplied local profile enables only `CNStock` and `USStock`, with `CNStock` as the default.

KCPQ is research software. It does not provide investment advice, return guarantees, guaranteed real-time quotes, or an A-share broker connection.

## CN/US runtime market synchronization — 2026-12-02

- Scheduler startup enqueues one incremental history pass, and Celery beat runs bounded synchronization every 60 seconds by default. Each pass reads the current active watchlists for all users; newly added symbols are included without another manual catalog sync.
- Runtime scope is limited to active `CNStock`/`USStock` watchlist symbols, the existing eight A-share indices, and `^GSPC`, `^NDX`, and `^DJI`. It does not download whole-market history. Existing explicitly requested whole-catalog maintenance jobs remain separate.
- XSHG and XNYS calendars gate live quote requests independently. Closed markets do not receive live quote requests, while historical gap repair may still run. Redis leases suppress duplicate startup/beat passes; provider tasks have finite retries.
- A-share history continues through the existing AKShare import jobs and production SQLite warehouse. Runtime imports are claimed ahead of the older backlog. If a completed provider response still ends before the target session, the same job is requeued after five minutes rather than creating a new job every minute. Validated Tencent observations supply watched-stock quotes. US daily bars are idempotently stored in PostgreSQL by `(symbol, bar_date)` and read locally before provider fallback.
- The default incremental history window is 400 calendar days. Runtime configuration is documented under [Local market data](#local-market-data). Legacy market-catalog startup and periodic synchronization are disabled; only China and US equity market entries are exposed.

Local acceptance on 2026-12-02 verified startup/minute scheduling, dynamic watchlist history for a temporary AMZN entry (276 daily bars), eight A-share index histories (261 rows each through 2026-12-02), and the seven existing US watchlist/index series (276 rows each through 2026-12-01). For the two watched A shares, Tencent returned history through 2026-12-01 against a 2026-12-02 calendar target; the import receipt records `actual_end` and the same job is retried after five minutes. Actual open-market quote collection still requires a trading-session acceptance; the closed-market and open-market branches have focused tests.

Verification included 108 focused backend tests passing with nine opt-in integration tests skipped locally, all ten import-job tests passing against isolated real PostgreSQL schemas, 728 desktop and 184 mobile unit tests, both production builds, Compose validation, and healthy local services. The scoped legacy cleanup removed 3 watchlist rows, 990 system-universe members, 11 aliases, 19,549 symbol mappings and 13,911 non-CN/US assets. CN/US rows, Mixed universes, private CNStock universes and business history were retained.

## Desktop index overview and calendar charts — 2026-11-15

The desktop entry at `http://127.0.0.1:18888/#/market-overview` shows eight observed A-share indices, daily sparklines, multi-index daily overlays, six price features and the available overseas reference factors. The shared workspace theme controls panels, typography and borders. Selected indices use relative changes from a common starting date, with gaps preserved. The default comparison selects SSE Composite and CSI 300 over three months. Cards retain original index points and provider timestamps. The former `/broker-accounts` page redirects to this overview.

Authenticated `GET /api/kcpq/data/market-overview` reads a shared production SQLite cache. A token-fenced, finite Celery task refreshes the fixed Tencent index set at most once per 30 seconds. Provider failures retain explicitly identified cached observations. The online acceptance collected eight quotes and 260 daily rows per index. On the Sunday acceptance date, the provider observations are dated 2026-11-13 and the page shows the closed-market state. Provider delays and latest-revision-only index history remain explicit.

The Indicator IDE toolbar offers **1D, 1W, 1M, 3M and 6M**. Month, quarter and half-year charts aggregate the local daily SQL data using calendar periods and exchange closing times. API values are `1mo`, `3mo` and `6mo`. Completed periods are displayed. Coverage metadata retains expected and observed sessions and unknown previous closes. Existing cached panes with unsupported periods fall back to daily charts.

This change passed 55 focused backend, 728 desktop and 10 Agent alignment tests. Six normal HTTP/calendar-SQL comparisons matched field by field. Browser checks covered index selection/removal, empty-state recovery, chart ranges, feature focus, Chinese/English, both themes and a 390-pixel viewport. The repaired chart-container reuse issue and screenshots are recorded in [design QA](design-qa.md). Runtime and alignment receipts are under `backend_api_python/data/acceptance/market-overview-*.json`.

## Main-board SQL dataset — 2026-11-15

The production profile covers Shanghai and Shenzhen main-board A shares, including former SME-board securities. Beijing, ChiNext and STAR are excluded. Archived SSE/SZSE rosters classify **3,499 issuer candidates** as **3,194 listed, 293 delisted and 12 unresolved historical or issuance identities**. The default current-stock universe uses the 3,194 verified listings. Original roster bytes, SHA-256 hashes, collection times and immutable pool snapshots are retained.

| Dataset | Stored bars | Securities | Requested interval |
| --- | ---: | ---: | --- |
| Daily | **8,137,042** | **3,407** | 2015-01-01 through 2026-11-13 |
| Native five-minute | **765,170** | **3,192** | 2026-11-09 through 2026-11-13 |
| Native one-minute sample | **1,190** | **1** | 2026-11-09 through 2026-11-13 |

- Both whole-catalog jobs **#5/#7** reached terminal results for all **3,499 candidates**, with 3,491 successful or evidenced outside-window outcomes and **8 unavailable candidates** each. Failed candidates are `001235.SZ`, `002257.SZ`, `002525.SZ`, `002710.SZ`, `002720.SZ`, `601206.SH`, `603302.SH` and `603361.SH`. Their bounded retry evidence is retained.
- Tencent supplies 8,136,388 daily bars. The Sina daily-price fallback recovered **654** historical `601313.SH` bars. `600849.SH` has positive provider evidence ending in 2010, before the requested window. The warehouse retains **2,472 daily rows across three unresolved historical codes**, with identity and historical-code dates explicitly qualified. All stored bars use share/CNY units and raw prices.
- The portable local SQLite snapshot at `backend_api_python/data/kcpq_cn_mainboard.db` is **1,690,202,112 bytes**, exported at **2026-11-15 17:58 Shanghai time**. Its local manifest at `backend_api_python/data/kcpq_cn_mainboard.manifest.json` records SHA-256 and counts. These mutable data artifacts are not included in the source release; use the export script below to regenerate them. The compact, transactionally consistent export and host copy passed integrity, count and hash checks.
- Enabled updates write the live `/app/data/kcpq_cn_mainboard.db` in Docker volume `kcpq_backend_data`. The dated export snapshot remains a local artifact. Acceptance data remains at `/app/data/kcpq_cn_market.db`. PostgreSQL owns business state, jobs, leases and schedules.
- Whole-catalog parents handle the client-side 100-symbol import limit through bounded child work. Queries retain continuous cursors and source/coverage metadata. Daily, minute and completed-week readers, charts and backtests use the SQL path. Eight same-source/window SDK, SQL and authenticated HTTP samples matched field by field. Repeat jobs **#9/#10** changed zero rows across 20 securities each, retaining **100 daily and 4,800 five-minute bars** unchanged.
- Shanghai-time updates are enabled at **18:30 and 21:30 on weekdays** for daily bars, **16:10 on weekdays** for five-minute bars, and **03:00 on Sundays** for repair. Due jobs calculate the latest completed exchange session dynamically. Import execution retains two concurrent claims, expiring one-second wakeups and durable retry state.
- Reference capture collected **8,484 observations** from FRED S&P 500/Nasdaq-100 and Cboe VIX, with **11 research factor observations**. Weekday updates run at **08:30 and 13:00**. Actual first collection time controls visibility. Original historical vintages and out-of-sample incremental evaluation remain pending.
- Normal HTTP backtest run **#6** completed a historical 100-share T+1 round trip and saved a v4 reference snapshot. An independent HTTP-blocked backtest process completed five SQL bars and two fills. A browser with external-domain requests blocked rendered 240 real five-minute bars. Regression suites passed **733 backend, 721 desktop, 184 mobile, 10 Agent alignment and 50 MCP tests**, with Compose, Ruff and production-build checks.

The local quality receipt at `backend_api_python/data/acceptance/mainboard-sql-quality.json` (not included in the source release) records zero synthetic/CSV rows, invalid OHLCV, duplicate primary keys, gross amount/volume unit outliers or bars outside observed listing boundaries. **1,314 unknown previous closes remain SQL NULL**. Five listed securities have their latest daily bar before 2026-11-13. **110 listed securities have 1,582 unverified five-minute gaps**. The one-minute sample has ten missing regular minute slots. Historical ST/suspension/ex-right states, adjustment factors, original fundamental vintages and effective historical-code dates remain partial.

A rollout profile-routing pause, maintenance-wakeup backlog and **1,818 historical volume-unit errors** were corrected. Volume corrections retain before/after SQL revisions and adapter unit evidence. The original synthetic real-clock account acceptance still waits for actual sessions on **2026-11-16 and 2026-11-17**. Its driver uses the mobile login slot, so same-account mobile sessions replace each other. Browser checks ran separately from that driver. Full job, alignment, offline and export receipts are under `backend_api_python/data/acceptance/mainboard-*.json`.

## Implemented in this workspace

- Canonical instruments such as `CNStock:600519.SH` and `USStock:AAPL`, with a production main-board A-share catalog and an explicitly selected acceptance-data profile.
- A portable SQLite warehouse for daily bars, completed weekly aggregates, native minute bars, and complete intraday aggregation. PostgreSQL stores business state. Local reads use the configured warehouse.
- Authenticated local-data APIs for coverage and gaps, synthetic initialization, source-labeled daily/minute CSV import, K-line reads, dated market observations, and durable AKShare import jobs. Writes require an administrator.
- Deterministic synthetic samples for `600519.SH`, `000001.SZ`, and `830799.BJ`. These samples are **not historical market data**.
- Strategy V2 backtests with A-share T+1 sellable quantity, long-only targets, board-aware buy quantities, odd-lot full sales, cash limits, minimum commission, sell-side stamp duty, transfer fees, and slippage.
- Twenty-five research-only templates adapted from [`KNN_Hyper_quantum`](https://github.com/zhaozhenxiong/KNN_Hyper_quantum) commit `52add50a40bab6a70de51884da3f80349bdeedaa`: 16 rule strategies, three weighted combinations, five signal experts, and the default `knn60_multimodal40` cross-sectional KNN core. New portfolio drafts load this default through the backend template catalog; a blank draft remains available.
- The default core uses a fixed ten-stock CNStock research pool, not a point-in-time CSI 300 membership claim. It ranks calibrated KNN predictions causally and targets next-open entry and T+6-open exit. No trained multimodal predictions or CUDA service are shipped, so the default explicitly falls back to 100% KNN rather than claiming the full 60/40 multimodal engine is running.
- Raw execution prices and explicit price-adjustment provenance. Content-addressed market, fundamental and v4 reference snapshots retain market metadata, values, input hashes and revision provenance.
- A-share signal virtual accounts with CNY cash accounting, T+1 sellable quantity, long-only order validation, board-aware quantities, and A-share fees.
- Shared observation-time, source, suspension, and directional price-limit checks for initial orders and pending-order matching. Account, position, fee, and fill writes use a PostgreSQL transaction with idempotent replay.
- CNStock historical-statement synchronization with precise availability, append-only revisions, as-of/known-at reads, coverage reporting, and persistent background jobs. Source vintage and missing fields are reported explicitly.
- Resumable public-filing archives with immutable PDF hashes, page/unit evidence, historical share observations, authenticated original downloads, and private-universe selection.
- Trading-worker-owned intraday schedules on closed daily data, with persisted strategy state and purchase-date recovery.
- Local auto-login that still issues real JWTs and enforces database roles, loopback/proxy checks, and endpoint permissions.
- Independent local Compose names and volumes so KCPQ does not reuse the original QuantDinger containers or data.
- Version-tag releases use the root GitHub Actions workflows to publish signed multi-architecture backend, desktop frontend, and mobile H5 images at `ghcr.io/zhaozhenxiong/kcpq-backend`, `ghcr.io/zhaozhenxiong/kcpq-frontend`, and `ghcr.io/zhaozhenxiong/kcpq-mobile`. Both Compose files use these KCPQ packages by default.
- A desktop local-data administration page with English and Chinese text.
- Desktop and mobile defaults for `CNStock`, `600519.SH`, daily bars and CNY spot context, plus US-equity watchlists, charts and research. AI Research filters restored watchlist entries to the enabled CN/US markets.

The inherited repository still contains compatibility code for legacy strategy source, payment providers, optional online research modules, and other upstream integrations. Public market creation, search, watchlists, Agent authorization, and new strategy defaults are restricted to China and US equities; legacy source parsing is retained only so historical user strategies remain readable. Presence of compatibility code is not an enabled or verified market capability.

## Quick start

Requirements: Docker with Compose v2. The startup script creates a local `.env` with generated secrets; never commit that file.

```bash
./scripts/start_local.sh
```

The local profile disables registration, external broker accounts, live trading, agent live trading, and legacy market-catalog synchronization. It enables `CNStock` and `USStock`, local A-share data mode, runtime CN/US watchlist/index synchronization, and local auto-login. The desktop is at `http://127.0.0.1:18888`, mobile H5 at `http://127.0.0.1:18889`, and the backend at `http://127.0.0.1:15000`. PostgreSQL, cache Redis, and Kafka use host ports `15432`, `16379`, and `29093`; these defaults avoid collisions with an existing QuantDinger stack.

Stop services without deleting their data volumes:

```bash
./scripts/stop_local.sh
```

The initialization service creates 160 synthetic daily bars per demo symbol, ending on the latest completed Shanghai Stock Exchange session by default. Repeated demo imports can produce separate covered ranges rather than one continuous history; inspect coverage before choosing a backtest period. Override only the demo end date when needed:

```bash
KCPQ_DEMO_END_DATE=2025-12-31 ./scripts/start_local.sh
```

## Local market data

The local Compose profile selects `production` at `/app/data/kcpq_cn_mainboard.db`. The `acceptance` profile uses `/app/data/kcpq_cn_market.db`. Bare-metal code selects `KCPQ_CN_DATA_PROFILE`, whose default `legacy` profile resolves `backend_api_python/data/kcpq_cn_market.db`. PostgreSQL stores durable business state and import/update commands.

The desktop local-data page provides whole-main-board builds, incremental updates, job recovery and explicit production/acceptance selection. Exchange-roster collection can also run through the authenticated local administrator API.

```bash
python3 backend_api_python/scripts/sync_cn_master.py
```

Warehouses created before nullable previous-close support use the explicit reviewed SQLite migration. The running production and acceptance warehouses have already been migrated.

```bash
docker exec kcpq-backend python scripts/migrate_cn_market.py --profile production
```

Export a consistent, compact SQL snapshot and its SHA-256/count manifest from the durable Docker warehouse.

```bash
docker exec kcpq-backend python scripts/export_cn_data.py --profile production --output /app/data/exports/kcpq_cn_mainboard.db
```

Initialize or inspect the demo warehouse from `backend_api_python/`:

```bash
../.venv/bin/python scripts/init_cn_data.py --demo --days 160 --end-date 2025-12-31
```

```bash
../.venv/bin/python scripts/init_cn_data.py --status
```

Import a CSV with `date,open,high,low,close,volume` columns:

```bash
../.venv/bin/python scripts/init_cn_data.py --csv /absolute/path/to/bars.csv --symbol 000001.SZ
```

Configuration:

| Variable | Local default | Meaning |
|---|---|---|
| `ENABLED_MARKETS` | `CNStock,USStock` | Enabled equity markets; the configuration can only narrow the supported pair |
| `RUNTIME_MARKET_DATA_ENABLED` | `true` | Enable startup gap repair and bounded runtime synchronization |
| `RUNTIME_MARKET_SYNC_INTERVAL_SEC` | `60` | Celery beat interval; values below 15 seconds are clamped to 15 |
| `RUNTIME_MARKET_HISTORY_DAYS` | `400` | Incremental history window in calendar days, clamped to 30–3650 |
| `US_MARKET_DATA_LOCAL_FIRST` | `true` | Read US daily bars from PostgreSQL before provider fallback |
| `KCPQ_CN_DATA_MODE` | `local` | `local`, `hybrid`, or `online` for legacy routing. Production reads SQL and refreshes through import jobs |
| `KCPQ_CN_DATA_PROFILE` | `production` in local Compose | Server-owned production, acceptance or legacy routing |
| `KCPQ_CN_PRODUCTION_DB` | `/app/data/kcpq_cn_mainboard.db` | Production SQLite warehouse |
| `KCPQ_CN_ACCEPTANCE_DB` | `/app/data/kcpq_cn_market.db` | Acceptance SQLite warehouse |
| `KCPQ_CN_DATA_DB` | platform path above | Legacy SQLite path |
| `KCPQ_CN_PRICE_ADJUST` | empty | Empty means raw execution prices; adjustment must be explicit |
| `KCPQ_CN_MAX_PRICE_AGE_SECONDS` | `120` | Maximum provider-observation age accepted by the signal simulator |

Local-data endpoints under `/api/kcpq/data` include `GET /status`, `POST /demo`, `POST /import`, `GET /klines?timeframe=1d`, `POST /online-import`, job status/retry/latest routes, `GET /mainboard-catalog`, `GET`/`POST /update-schedules`, `GET`/`POST /reference-sync`, and `GET`/`POST /observations`. Authentication is required. Data writes require the admin role. CSV imports accept an explicit source label and timeframe. Import jobs record provider, interval, inserted/updated/unchanged rows, failures, and retries.

Paper execution requires an observation with a provider timestamp and current-session trading status. Import explicit observations/status through the administrator endpoint or `scripts/import_cn_observations.py`. Historical ST, suspension, and listing-window coverage depends on the supplied state data. Online raw-price imports require verified adjustment factors before adjusted reads are enabled.

## A-share execution model

- Main-board and Beijing buy quantities use 100-share lots.
- STAR Market buys start at 200 shares and then increment by one share.
- A remaining odd lot may be sold in one order.
- Shares bought today are not sellable until a later session.
- Short targets, short virtual orders, and leverage are not enabled for A-shares.
- Cash accounting includes executed notional, minimum commission, sell-side stamp duty, transfer fees, and slippage.
- Backtests use closed bars and scheduled/current-open or signal-next-open fills. A later quote is not substituted for missing historical bars.

Backtest results record the data mode, adjustment mode, snapshot ID, ruleset version, settlement rule, fee model, and execution assumptions. These reports describe simulations, not expected returns.

## Development and verification

Create an isolated Python environment and install the locked backend dependencies. Run focused tests from `backend_api_python/`:

```bash
../.venv/bin/python -m pytest tests/test_cn_backtest_execution.py tests/test_cn_market_rules.py tests/test_cn_stock_offline_source.py tests/test_local_cn_stock_store.py tests/test_kcpq_data_routes.py tests/test_signal_virtual_account.py -q
```

Strategy sandboxes require Linux resource-limit support. On macOS, run the Strategy V2 suites in the Linux backend test image rather than disabling sandbox protections.

Validate the local Compose combination:

```bash
docker compose -f docker-compose.yml -f docker-compose.build.yml -f docker-compose.local.yml config --quiet
```

Desktop unit tests and build:

```bash
pnpm --dir QuantDinger-Vue test:unit
```

```bash
pnpm --dir QuantDinger-Vue build
```

Mobile unit tests:

```bash
pnpm --dir QuantDinger-Mobile test:unit
```

### Earlier acceptance-profile snapshot — 2026-11-15

- Linux backend focused regressions passed **598 tests**, including isolated real PostgreSQL accounting and PIT cases, with 2 warnings. Agent contract alignment passed **10 tests**. Desktop passed **721**, mobile **184**, and MCP **50**. Compose validation, Ruff, and all three production images passed.
- The warehouse preserves the original three synthetic securities and 960 daily bars. An independent synthetic acceptance instrument adds five daily bars and 240 native one-minute bars. Real `600000.SH` imports add 10 daily bars for 2025-11-03 through 2025-11-14 and 96 native five-minute bars for 2026-11-12 through 2026-11-13. The inspected total is five instruments, 975 daily bars, and 336 native minute bars.
- The normal administrator API, PostgreSQL job, Celery worker, and SQLite path completed the real five-minute import. Its incremental replay inserted and updated zero rows and retained 96 unchanged rows. Eastmoney minute failures use the bounded Sina fallback with explicit provider and volume-unit provenance. The separate daily incremental job exhausted its three attempts after provider connection failures.
- Persisted backtest run #3 used the 96 real five-minute bars and eight completed hourly aggregates. It recorded one 100-share buy and a sale on the following historical trading day. Fee, fill timing, position, cash, and final-equity reconciliation passed.
- Persisted run #4 combined synthetic daily prices with qualified provider financial revisions. Its v3 snapshot retains numeric fundamentals and revision provenance. Both runs completed through the normal HTTP backtest-job entry point.
- Real-browser checks verified the mobile five-minute/hourly chart and explicit historical/synthetic source labels. The inspected mobile chart session finished with zero console errors or warnings. The desktop local-data page remains readable in the dark theme.
- The initial original-filing acceptance scope is `600519.SH` announcements from 2025-01-01 through 2026-11-15. Normal API jobs captured all eight listed reports in batches of 3 + 3 + 2, with zero remaining or failed documents. A no-op replay retained eight immutable financial revisions. All eight authenticated PDF downloads matched their stored SHA-256 hashes, and a browser download passed the same check. The desktop archive session finished with zero console errors or warnings.
- These eight reports cover periods from 2024-12-31 through 2026-09-30 and announcements from 2025-04-03 through 2026-10-31. One unit-verified share observation establishes 1,252,270,215 shares effective 2025-12-31. Latest quarterly revenue, earnings, TTM earnings, and parent equity agree with the separate AKShare statement source.
- Archive coverage remains **partial**. Issuer PDF copies use collection-time availability and `observed_original_copy` vintage status while exchange-original byte binding awaits verification. The CNINFO historical-share endpoint currently fails TLS requests. Latest archive fields still missing are `total_debt`, `debt_to_equity`, `market_cap`, `pe_ratio`, and `pb_ratio`. That archive check used synthetic acceptance-profile prices, and its stored archive valuations remain unresolved. Full historical share events, stock-pool membership, and original revision coverage remain incomplete. The initial parser verification covers recognized `600519.SH` consolidated-report templates.
- AKShare financial-statement retrieval has a 90-second process deadline. Public issuer indexes and security catalogs refresh after a five-minute cache TTL. Archive evidence is saved under `backend_api_python/data/acceptance/`, and content-addressed PDFs under `/app/data/fundamental_filings/` in the persistent `kcpq_backend_data` Docker volume. Bare-metal runs use `backend_api_python/data/fundamental_filings/` by default.
- The real-clock synthetic-input acceptance driver is running for strategy #2. It currently waits for an actual open session. The earliest configured buy is 2026-11-16, followed by a same-day T+1 rejection check, worker restart recovery, and a later-session sale on 2026-11-17. Its current evidence is in `backend_api_python/data/acceptance/cn-paper-wall-clock.json`. The host and Docker services must remain running for this flow.

### Verification snapshot — 2026-11-14

- Linux backend focused suite: **97 passed**, 2 warnings. Desktop: **716 passed**. Mobile: **183 passed**. MCP: **50 passed**, 1 warning.
- Local Compose validation and Docker production builds for the backend, desktop, and mobile passed.
- Real-browser checks covered loopback auto-login, local-data coverage, A-share strategy-source configuration, persisted backtest run #2, mobile local daily bars and chart, and mobile AI Research. The mobile home, chart, and AI Research checks finished with no console errors or warnings.
- The inspected local warehouse contained three synthetic securities and 960 daily bars through **2026-11-13**. Run #2 used the separate 2025-05-13 to 2025-12-31 synthetic range: its 2025-05-13 signal filled 400 shares at the 2025-05-14 open for CNY 8,012.00, with CNY 5.0801 in commission and transfer fees. Ledger cash was CNY 11,982.92 and reconciliation passed. These values verify accounting behavior, not investment performance.

The weekend order in this earlier verification remained deferred/open. Current implementation and acceptance progress are tracked in the optimization plan.

See [`docs/architecture/KCPQ_A_SHARE_PLAN.md`](docs/architecture/KCPQ_A_SHARE_PLAN.md) for the full migration scope and acceptance checklist. Current limitations and verified results must be updated with each implementation change; do not infer end-to-end acceptance from unit tests alone.

## API, agents, and MCP

The upstream API and agent architecture is retained. Start with:

- [Human API documentation](docs/api/README.md)
- [Agent Gateway and MCP documentation](docs/agent/README.md)
- [MCP package documentation](mcp_server/README.md)
- [Strategy development guide](docs/trading/STRATEGY_DEV_GUIDE.md)
- [Live-trading safety](docs/trading/LIVE_TRADING_SAFETY.md)

The Human API, Agent Gateway, and MCP guides use KCPQ loopback ports and `CNStock` examples. Agent requests are constrained by both the token allowlist and the server-side market policy. Generic schema descriptions for other markets document optional upstream-compatible deployments; they are not enabled by the KCPQ local profile.

## Supported Tools

| Name | Description |
|---|---|
| [KCPQ MCP Server](mcp_server/README.md) | The `quantdinger-mcp` package exposes 58 tenant-scoped tools for China A-share and US-equity research, strategy source management, backtests, observations, and safety-gated workflows. The local client entry is in `.rulesync/mcp.json`. |

## Supported Agents

| Name | Description |
|---|---|
| [Cursor, Claude Code, Codex, and other MCP clients](docs/agent/MCP_SETUP.md) | Connect through stdio or an authenticated network transport with a least-privilege Agent Token. |
| [Custom Agent Gateway integrations](docs/agent/AGENT_QUICKSTART.md) | Use the versioned HTTP contract, scoped tokens, idempotency keys, and bounded backtest jobs directly. |

## Security and licensing

Local auto-login is for loopback development only. Production profiles must leave it disabled. Keep tenant isolation, JWT validation, administrator authorization, idempotency, audit records, and explicit high-risk-operation confirmation intact.

KCPQ is distributed under Apache License 2.0. QuantDinger and its original notices remain the work of their respective authors; see [LICENSE](LICENSE) and the upstream project for attribution. This workspace is a derived implementation and is not presented as an official Open Byte Inc. product.

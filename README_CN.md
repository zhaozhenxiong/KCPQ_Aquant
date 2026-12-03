# KCPQ

KCPQ 是从 [QuantDinger](https://github.com/OpenByteInc/QuantDinger) 衍生的本地优先中国 A 股与美股量化研究平台。保留上游 Flask、PostgreSQL、Redis、Kafka、Strategy API V2、Vue 桌面端、移动端、Human API、Agent Gateway 与 MCP 架构；随附的本地配置只启用 `CNStock` 和 `USStock`，默认市场为 `CNStock`。

KCPQ 仅用于量化研究，不提供投资建议、收益承诺、有保证的实时行情或 A 股实盘券商连接。

## 中美运行时行情同步（2026-12-02）

- scheduler 启动时入队一次增量历史补数，Celery beat 默认每 60 秒执行一次有界同步。每次动态读取所有用户当前有效的自选股，新增标的无需再手动执行市场目录同步。
- 运行范围仅限有效的中美自选股、现有八个 A 股指数，以及 `^GSPC`、`^NDX`、`^DJI`。运行时不会下载全市场历史；已有的显式全目录维护任务保持独立。
- XSHG 与 XNYS 日历分别控制实时行情请求。休市时不发送实时报价请求，但仍可修复历史缺口；Redis 租约抑制重复启动和调度，供应商任务采用有限重试。
- A 股历史继续复用 AKShare 导入任务和正式 SQLite 行情库，运行时导入优先于历史积压领取。若供应商成功响应的实际截止日仍早于目标交易日，同一任务间隔五分钟后重新入队，不会每分钟创建新任务。校验后的腾讯观测提供自选股报价。美股日线以 `(symbol, bar_date)` 幂等写入 PostgreSQL，读取时本地优先、失败后回退供应商。
- 默认增量历史窗口为 400 个自然日，配置见[本地行情库](#本地行情库)。旧市场目录的启动和周期同步已停用，新建市场入口只开放中国股市与美股。

2026-12-02 本地验收验证了启动/分钟调度、新增临时 AMZN 自选后自动补入 276 根日线、八个 A 股指数各 261 根历史（截至 2026-12-02），以及原有七个美股自选股/指数序列各 276 根历史（截至 2026-12-01）。两只 A 股自选股的腾讯历史在目标交易日为 2026-12-02 时实际返回到 2026-12-01；导入回执记录 `actual_end`，同一任务五分钟后重试。实际开盘时段的实时报价采集仍待交易时段验收，休市与开盘分支均已有聚焦测试。

本轮 108 项后端聚焦测试通过，九项需显式开启的集成测试在本机默认跳过；十项导入作业测试在隔离的真实 PostgreSQL schema 中全部通过。桌面 728 项、移动 184 项单测及两端生产构建通过，Compose 校验和本地服务健康检查通过。旧数据定向清理删除 3 条非中美自选、990 条系统股票池成员、11 条别名、19,549 条标的映射和 13,911 条资产目录；中美数据、Mixed 股票池、CNStock 私有股票池及业务历史均保留。

## 桌面大盘指数与日历周期图表（2026-11-15）

桌面入口 `http://127.0.0.1:18888/#/market-overview` 展示八个 A 股指数观测、日线折线缩略图、多指数日线叠加、六项价格特征和已采集的海外参考因子。面板、字体及边框沿用工作区主题。多选指数按共同起点的涨跌幅对比，缺失观测保留空缺。默认选择上证指数与沪深300，对比近三个月。卡片保留原始指数点位及供应商时间。原 `/broker-accounts` 页面跳转到该大盘页。

带鉴权的 `GET /api/kcpq/data/market-overview` 读取正式 SQLite 共享缓存。带令牌 fencing 的有限 Celery 任务采集固定腾讯指数，每30秒最多刷新一次。供应商失败时保留明确标记的缓存观测。在线验收取得八个指数报价及各260根日线。验收日为周日，供应商观测时间为2026-11-13，页面显示休市。供应商延迟与指数历史仅含最新修订版的限制已明确记录。

指标 IDE 工具栏提供 **1D、1W、1M、3M、6M**。月线、季线和半年线从本地 SQL 日线按自然日历周期及交易所收盘时刻聚合，接口值为 `1mo`、`3mo`、`6mo`，展示已完成周期。覆盖元数据保留预期与已观测交易日数，以及未知前收盘值。旧缓存图窗中的其他周期恢复为日线。

本轮55项后端聚焦、728项桌面及10项 Agent 对齐测试通过，六组正常 HTTP 与日历周期 SQL 聚合逐字段一致。浏览器检查覆盖指数增删、空状态恢复、区间切换、特征焦点、中英文、深浅主题及390px窄屏。主图容器复用问题的修复与截图记录于 [设计验收](design-qa.md)，运行及对齐回执位于 `backend_api_python/data/acceptance/market-overview-*.json`。

## 主板 SQL 数据集（2026-11-15）

正式配置覆盖沪深主板 A 股，包含原中小板，排除北交所、创业板和科创板。交易所原始名单将 **3,499 个发行人候选**核验为 **3,194 个在市、293 个退市、12 个旧代码或发行身份待核验**。默认当前股票池采用 3,194 个已核验在市标的，保留名单原文、SHA-256、采集时刻和不可变池快照。

| 数据集 | 已存根数 | 证券数 | 请求区间 |
| --- | ---: | ---: | --- |
| 日线 | **8,137,042** | **3,407** | 2015-01-01 至 2026-11-13 |
| 原生五分钟线 | **765,170** | **3,192** | 2026-11-09 至 2026-11-13 |
| 原生一分钟样本 | **1,190** | **1** | 2026-11-09 至 2026-11-13 |

- 全池任务 **#5/#7** 均已结束全部 **3,499 个候选**的处理，各有 3,491 个成功或具备窗口外证据的结果，以及 **8 个不可用候选**。失败代码为 `001235.SZ`、`002257.SZ`、`002525.SZ`、`002710.SZ`、`002720.SZ`、`601206.SH`、`603302.SH`、`603361.SH`，保留有限重试证据。
- 腾讯提供 8,136,388 根日线，新浪价格载荷回退补入 **654 根** `601313.SH` 历史日线。`600849.SH` 的供应商历史截止到 2010 年，早于请求窗口。仓库保留三个身份待核验旧代码的 **2,472 根日线**，历史代码生效日期仍待核验。存储使用原始价格、股/CNY 单位。
- 本地可移植 SQLite 快照 `backend_api_python/data/kcpq_cn_mainboard.db` 大小为 **1,690,202,112 字节**，导出于 **2026-11-15 上海时间 17:58**。本地清单 `backend_api_python/data/kcpq_cn_mainboard.manifest.json` 记录 SHA-256 和行数。这些可变数据产物未包含在源码发布中，可通过下方导出脚本重新生成；压缩空闲页的一致性导出及本地副本均已通过完整性、数量与哈希核对。
- 自动更新写入 Docker 卷 `kcpq_backend_data` 中的运行库 `/app/data/kcpq_cn_mainboard.db`。带日期的导出快照保留为本地产物，验收库位于 `/app/data/kcpq_cn_market.db`。PostgreSQL 持有业务事实、任务、租约与更新计划。
- 全池主任务通过后台受限子任务处理客户端每次 100 只的导入限制，查询保留连续游标及来源、覆盖元数据。日线、分钟线、完整周线、图表与回测共用 SQL 读取链路。八组同源同窗 SDK、SQL 和带鉴权 HTTP 样本逐字段一致。增量重放任务 **#9/#10** 各完成 20 只，新增和更新均为零，保留 **100 根日线、4,800 根五分钟线**不变。
- 已启用上海时间工作日 **18:30、21:30** 日线更新、工作日 **16:10** 五分钟线更新及周日 **03:00** 修复。到期任务动态计算最近已完成交易日，保留两项并发领取、可过期的一秒唤醒及持久重试状态。
- 海外参考采集获得 FRED S&P 500、Nasdaq-100 和 Cboe VIX 的 **8,484 条行情**及 **11 条研究因子观测**。工作日 **08:30、13:00** 更新，按实际首次采集时间控制可见性。历史原始版本及样本外增量评价仍待补齐。
- 正常 HTTP 回测 run **#6** 完成历史 100 股 T+1 买卖并保存 v4 参考快照。独立进程阻断 HTTP 后完成五根 SQL 日线、两次模拟成交，浏览器屏蔽外域请求后显示 240 根真实五分钟线。回归通过 **733 项后端、721 项桌面、184 项移动、10 项 Agent 对齐及 50 项 MCP 测试**，Compose、Ruff 和生产构建检查通过。

本地质量回执 `backend_api_python/data/acceptance/mainboard-sql-quality.json`（未包含在源码发布中）中的合成/CSV 行、非法 OHLCV、主键重复、成交额/成交量严重单位偏差、已观测上市窗口之外的价格行均为零。**1,314 个未知前收盘值按 SQL NULL 保留**。五个在市标的的最新日线早于 2026-11-13，**110 个在市标的有 1,582 个五分钟空缺**，一分钟样本有十个常规分钟空缺。历史 ST、停牌、除权状态、复权因子、基本面原始版本和历史代码生效日期仍为部分覆盖。

发布中的数据配置路由暂停、维护唤醒队列积压及 **1,818 条历史成交量单位错误**均已修正，成交量修订保留前后值及单位依据。原合成真实时钟账户验收仍等待 **2026-11-16、2026-11-17** 实际交易时段。驱动占用 mobile 登录槽，同账号移动端会话会互相替换，本轮浏览器检查已与驱动错开执行。全池结果、接口对齐、离线验收及导出回执位于 `backend_api_python/data/acceptance/mainboard-*.json`。

## 当前已经实现

- 支持 `CNStock:600519.SH`、`USStock:AAPL` 等标准标的，A 股正式配置采用主板目录，验收配置显式选择。
- SQLite 保存日线、完整周线聚合、原生分钟线及完整盘中周期聚合。PostgreSQL 保存业务事实，本地读取使用指定行情库。
- 带鉴权的本地数据 API，覆盖缺口报告、合成初始化、带来源的日线/分钟 CSV 导入、周期查询、带时间的市场观测和持久化 AKShare 导入任务。写操作要求管理员角色。
- `600519.SH`、`000001.SZ`、`830799.BJ` 的确定性合成样本。**样本不是实际历史行情。**
- Strategy V2 回测支持 A 股 T+1 可卖数量、禁止做空、按板块买入数量、零股卖出、现金约束、最低佣金、卖出印花税、过户费和滑点。
- 从 [`KNN_Hyper_quantum`](https://github.com/zhaozhenxiong/KNN_Hyper_quantum) 提交 `52add50a40bab6a70de51884da3f80349bdeedaa` 适配 25 个仅研究模板：16 个规则策略、3 个加权组合、5 个信号专家和默认的 `knn60_multimodal40` 横截面 KNN 核心。新建组合草稿通过后端模板目录加载该默认策略，同时保留真正空白的草稿入口。
- 默认核心使用固定的十只 A 股研究池，不宣称其为沪深 300 的 point-in-time 历史成分。策略按因果顺序校准并排名 KNN 预测，目标为信号次日开盘入场、T+6 开盘退出。当前未附带已训练的多模态预测或 CUDA 服务，因此默认明确回退为 100% KNN，不宣称完整的 60/40 多模态引擎已经运行。
- 执行使用原始价格，复权方式显式记录。内容寻址行情、基本面及 v4 参考快照保留市场元数据、数值、输入哈希及修订来源。
- A 股信号模拟账户使用 CNY 现金账务、T+1 可卖数量、禁止做空、按板块数量和 A 股费用。
- 首次下单与挂单撮合共用观测时间、来源、停牌和方向性涨跌停校验。账户、持仓、费用及成交通过 PostgreSQL 事务写入，支持幂等回放。
- CNStock 历史财报同步支持精确可用时间、追加式修订、as-of/known-at 查询、覆盖报告及持久化后台任务，并展示来源版本覆盖与缺失字段。
- 可续传的公开公告归档，保留不可变 PDF 哈希、页码与单位证据、历史股本观测，提供带鉴权的原文下载及私有股票池选择。
- 日线策略的盘中调度由 trading-worker 持有，保留已收盘数据视图，支持策略状态及实际买入日期恢复。
- 本地免登录仍签发真实 JWT，并继续执行数据库角色、接口权限、回环地址与代理令牌校验。
- 独立 KCPQ Compose 容器名和数据卷，不复用原 QuantDinger 的容器与数据。
- 版本标签通过仓库根目录的 GitHub Actions 工作流发布带签名的多架构后端、桌面前端和移动 H5 镜像：`ghcr.io/zhaozhenxiong/kcpq-backend`、`ghcr.io/zhaozhenxiong/kcpq-frontend`、`ghcr.io/zhaozhenxiong/kcpq-mobile`。两个 Compose 文件均默认使用这些 KCPQ 镜像。
- 桌面端本地数据管理页及中英文文案。
- 桌面端与移动端默认使用 `CNStock`、`600519.SH`、日线和 CNY 现货上下文，并支持美股自选、图表与研究；AI Research 会按中美启用市场过滤恢复的自选股。

仓库仍保留旧策略源码解析、支付渠道、可选在线研究模块及其他上游集成的兼容代码。新建市场入口、搜索、自选股、Agent 授权和策略默认值均限于中美股票；旧标识解析仅用于保持历史用户策略可读。兼容代码的存在不代表相应市场已开放或经过验证。

## 一键本地启动

需要 Docker 和 Compose v2。启动脚本会创建包含随机密钥的本地 `.env`，该文件不得提交。

```bash
./scripts/start_local.sh
```

本地配置关闭注册、外部券商账户、实盘交易、Agent 实盘交易和旧市场目录自动同步；开启 `CNStock`、`USStock`、A 股本地数据模式、中美自选股/指数运行时同步与本地免登录。桌面地址为 `http://127.0.0.1:18888`，移动 H5 为 `http://127.0.0.1:18889`，后端为 `http://127.0.0.1:15000`。PostgreSQL、缓存 Redis、Kafka 的主机端口分别为 `15432`、`16379`、`29093`，避免与正在运行的 QuantDinger 冲突。构建源可用 `BUILD_REGION` 和 `NPM_CONFIG_REGISTRY` 覆盖。

停止服务但保留数据卷：

```bash
./scripts/stop_local.sh
```

初始化服务为每只示例证券生成 160 根合成日线，默认截止到上交所最近一个已完成交易日。重复导入样本可能形成多个分离的覆盖区间，不保证组成一段连续历史；选择回测区间前应先检查实际覆盖范围。需要时覆盖样本截止日期：

```bash
KCPQ_DEMO_END_DATE=2025-12-31 ./scripts/start_local.sh
```

## 本地行情库

本地 Compose 选择 `production`，对应 `/app/data/kcpq_cn_mainboard.db`。`acceptance` 对应 `/app/data/kcpq_cn_market.db`。裸机代码通过 `KCPQ_CN_DATA_PROFILE` 选择配置，默认 `legacy` 对应 `backend_api_python/data/kcpq_cn_market.db`。PostgreSQL 保存持久业务事实、导入和更新命令。

桌面本地数据页可执行全主板建库、增量更新、恢复任务，并显式切换正式与验收配置。交易所主数据也可通过带鉴权的本地管理员 API 采集。

```bash
python3 backend_api_python/scripts/sync_cn_master.py
```

旧版非空前收盘结构使用显式、经审阅的 SQLite 迁移。当前运行中的正式和验收库均已迁移。

```bash
docker exec kcpq-backend python scripts/migrate_cn_market.py --profile production
```

从 Docker 持久库导出一致、压缩空闲页的 SQL 快照，同时生成 SHA-256、行数清单。

```bash
docker exec kcpq-backend python scripts/export_cn_data.py --profile production --output /app/data/exports/kcpq_cn_mainboard.db
```

在 `backend_api_python/` 中初始化或查看样本：

```bash
../.venv/bin/python scripts/init_cn_data.py --demo --days 160 --end-date 2025-12-31
```

```bash
../.venv/bin/python scripts/init_cn_data.py --status
```

导入包含 `date,open,high,low,close,volume` 列的 CSV：

```bash
../.venv/bin/python scripts/init_cn_data.py --csv /absolute/path/to/bars.csv --symbol 000001.SZ
```

| 环境变量 | 本地默认值 | 作用 |
|---|---|---|
| `ENABLED_MARKETS` | `CNStock,USStock` | 已启用的股票市场；配置只能收窄这两个支持市场 |
| `RUNTIME_MARKET_DATA_ENABLED` | `true` | 启用启动补数和有界运行时同步 |
| `RUNTIME_MARKET_SYNC_INTERVAL_SEC` | `60` | Celery beat 调度间隔；低于 15 秒时按 15 秒执行 |
| `RUNTIME_MARKET_HISTORY_DAYS` | `400` | 增量历史窗口（自然日），限制在 30–3650 |
| `US_MARKET_DATA_LOCAL_FIRST` | `true` | 美股日线优先读取 PostgreSQL，失败后回退供应商 |
| `KCPQ_CN_DATA_MODE` | `local` | legacy 路由支持 `local`、`hybrid`、`online`。正式配置读取 SQL，通过导入任务刷新 |
| `KCPQ_CN_DATA_PROFILE` | 本地 Compose 为 `production` | 服务端正式、验收或 legacy 路由 |
| `KCPQ_CN_PRODUCTION_DB` | `/app/data/kcpq_cn_mainboard.db` | 正式 SQLite 行情库 |
| `KCPQ_CN_ACCEPTANCE_DB` | `/app/data/kcpq_cn_market.db` | 验收 SQLite 行情库 |
| `KCPQ_CN_DATA_DB` | 上述平台路径 | legacy SQLite 路径 |
| `KCPQ_CN_PRICE_ADJUST` | 空 | 空值表示执行使用原始价；复权必须显式选择 |
| `KCPQ_CN_MAX_PRICE_AGE_SECONDS` | `120` | 信号模拟成交允许的最大行情观测年龄，单位为秒 |

本地数据接口位于 `/api/kcpq/data`，包含 `GET /status`、`POST /demo`、`POST /import`、`GET /klines?timeframe=1d`、`POST /online-import`、任务查询/重试/最近任务、`GET /mainboard-catalog`、`GET`/`POST /update-schedules`、`GET`/`POST /reference-sync`，以及 `GET`/`POST /observations`。接口需要认证，数据写入要求管理员权限。CSV 支持显式来源和周期，导入任务记录供应商、区间、新增/更新/未变化行数、失败明细和重试。

模拟成交需要带供应商观测时间的价格及当日交易状态，可通过管理员接口或 `scripts/import_cn_observations.py` 显式导入。历史 ST、停牌及新股窗口覆盖取决于所提供的状态数据。在线原始价格导入需要已验证的复权因子后才能用于复权读取。

## A 股成交约束

- 主板和北交所买入按 100 股整手向下取整。
- 科创板买入最少 200 股，之后可按 1 股递增。
- 剩余零股允许一次性卖出。
- 当日买入的股票当日不可卖，之后交易日才转为可卖。
- A 股不允许做空，也不启用杠杆。
- 现金账务计入成交额、最低佣金、卖出印花税、过户费和滑点。
- 回测只使用已收盘 K 线，按预定当根开盘或信号次日开盘成交；历史缺口不得用之后的报价填充。

回测结果记录数据模式、复权方式、快照 ID、规则版本、交收规则、费用模型和执行假设。报告是模拟研究结果，不代表未来收益。

## 开发与验证

在 `backend_api_python/` 中运行聚焦测试：

```bash
../.venv/bin/python -m pytest tests/test_cn_backtest_execution.py tests/test_cn_market_rules.py tests/test_cn_stock_offline_source.py tests/test_local_cn_stock_store.py tests/test_kcpq_data_routes.py tests/test_signal_virtual_account.py -q
```

策略沙箱依赖 Linux 资源限制。macOS 上应在 Linux 后端测试镜像中运行 Strategy V2 测试，不能通过关闭沙箱保护来绕过失败。

验证本地 Compose 组合：

```bash
docker compose -f docker-compose.yml -f docker-compose.build.yml -f docker-compose.local.yml config --quiet
```

桌面测试和构建：

```bash
pnpm --dir QuantDinger-Vue test:unit
```

```bash
pnpm --dir QuantDinger-Vue build
```

移动端单元测试：

```bash
pnpm --dir QuantDinger-Mobile test:unit
```

### 早期验收配置记录——2026-11-15

- Linux 后端聚焦回归 **598 项通过**，包含隔离的真实 PostgreSQL 账务与 PIT 场景，产生 2 项警告。Agent 合同对齐 **10 项通过**。桌面 **721 项**、移动端 **184 项**、MCP **50 项**通过。Compose 校验、Ruff 及三套生产镜像构建通过。
- 本地库保留原有 3 只合成证券、960 根日线。独立合成验收证券新增 5 根日线和 240 根原生 1 分钟线。真实 `600000.SH` 导入新增 2025-11-03 至 2025-11-14 的 10 根日线，以及 2026-11-12 至 2026-11-13 的 96 根原生 5 分钟线。当前检查合计 5 只证券、975 根日线、336 根原生分钟线。
- 真实 5 分钟线已走通管理员 API、PostgreSQL 任务、Celery worker 和 SQLite。增量重放新增 0、更新 0、保留未变化的 96 根。Eastmoney 分钟请求失败后通过有时限的 Sina 回退保留供应商及成交量单位来源。独立的日线增量任务因供应商连接失败，用完 3 次有限重试。
- 已保存的回测 run #3 使用 96 根真实 5 分钟线和 8 根完整小时聚合，记录一笔 100 股买入及后续历史交易日卖出。手续费、成交时序、持仓、现金及最终权益对账通过。
- run #4 使用合成日线价格和已标注来源限制的供应商财务修订，v3 快照保留基本面数值和修订来源。两项回测均通过正常 HTTP 回测任务入口完成。
- 真实浏览器验证了移动端 5 分钟/小时图及历史、合成数据来源标记。该移动图表会话控制台错误和警告均为 0。桌面本地数据页深色主题显示已验证。
- 首批原始公告验收选择 `600519.SH`、公告区间 2025-01-01 至 2026-11-15。正常 API 任务按 3 + 3 + 2 批次缓存全部 8 份报告，剩余 0、下载失败 0。空操作重放后仍保留 8 条不可变财务修订。全部 8 份带鉴权 PDF 下载均通过存储 SHA-256 核对，浏览器下载也通过相同校验。桌面归档会话控制台错误与警告均为 0。
- 这 8 份报告覆盖 2024-12-31 至 2026-09-30 报告期，实际公告日期为 2025-04-03 至 2026-10-31。一条单位已核验股本观测确认 2025-12-31 的总股数为 1,252,270,215。最新单季营收、净利润、TTM 净利润及归母权益与独立 AKShare 财报来源一致。
- 归档覆盖仍为 **partial**。发行人 PDF 副本使用采集时间作为可用时间，版本覆盖标记为 `observed_original_copy`，交易所原件字节绑定仍待核验。CNINFO 历史股本接口当前请求出现 TLS 错误。最新归档仍缺少 `total_debt`、`debt_to_equity`、`market_cap`、`pe_ratio`、`pb_ratio`。该归档验收使用验收配置中的合成价格，其持久化归档估值保持待补。完整历史股本事件、历史股票池及原始修订覆盖尚未补齐。初始解析验收范围为 `600519.SH` 已识别的合并财报模板。
- AKShare 三类财报抓取设有 90 秒进程上限，公开发行人索引和证券目录缓存每 5 分钟刷新。归档证据位于 `backend_api_python/data/acceptance/`，当前 Docker 部署的内容寻址 PDF 位于持久卷 `kcpq_backend_data` 下的 `/app/data/fundamental_filings/`。裸机运行默认保存到 `backend_api_python/data/fundamental_filings/`。
- 真实时钟合成输入验收进程已为策略 #2 持续运行，当前等待实际开市。最早配置的买入日为 2026-11-16，随后检查同日 T+1 拒卖、worker 重启恢复，以及 2026-11-17 的后续交易日卖出。当前证据保存在 `backend_api_python/data/acceptance/cn-paper-wall-clock.json`，该流程需要本机及 Docker 服务持续运行。

### 验证记录——2026-11-14

- Linux 后端聚焦测试：**97 项通过**，2 条警告；桌面端：**716 项通过**；移动端：**183 项通过**；MCP：**50 项通过**，1 条警告。
- 本地 Compose 配置校验以及后端、桌面端、移动端 Docker 生产构建均通过。
- 真实浏览器已验收回环地址免登录、本地数据覆盖范围、A 股策略源码配置、持久化回测 #2、移动端本地日线与图表，以及移动端 AI Research。移动首页、图表和 AI Research 最终检查均无控制台错误或警告。
- 验收时本地库包含 3 只合成证券、960 根日线，截止到 **2026-11-13**。回测 #2 使用另一段 2025-05-13 至 2025-12-31 的合成区间：2025-05-13 的信号在 2025-05-14 开盘成交 400 股，成交额 8,012.00 元，佣金和过户费合计 5.0801 元；账本现金为 11,982.92 元，对账通过。这些数值用于验证账务行为，不代表投资表现。

这次早期验收中的周末订单保持 deferred/open。当前实现与验收进展记录于优化计划。

完整迁移范围和验收清单见 [`docs/architecture/KCPQ_A_SHARE_PLAN.md`](docs/architecture/KCPQ_A_SHARE_PLAN.md)。单元测试通过不等于端到端验收完成；实际验证结果与未覆盖限制需要随实现持续更新。

## API、Agent 与 MCP

保留了上游开放接口架构，入口文档：

- [Human API 文档](docs/api/README.md)
- [Agent Gateway 与 MCP 文档](docs/agent/README.md)
- [MCP 包文档](mcp_server/README.md)
- [策略开发指南](docs/trading/STRATEGY_DEV_GUIDE.md)
- [实盘安全说明](docs/trading/LIVE_TRADING_SAFETY.md)

Human API、Agent Gateway 与 MCP 指南已使用 KCPQ 回环地址和 `CNStock` 示例。Agent 请求同时受令牌白名单和服务端市场策略约束。契约中其他市场的通用字段说明用于兼容可选的上游部署，不代表已在 KCPQ 本地配置启用。

## Supported Tools

| Name | Description |
|---|---|
| [KCPQ MCP Server](mcp_server/README.md) | `quantdinger-mcp` 包提供 58 个租户隔离工具，覆盖中国 A 股与美股研究、策略源码、回测、只读观察和受保护的工作流；本地客户端配置见 `.rulesync/mcp.json`。 |

## Supported Agents

| Name | Description |
|---|---|
| [Cursor、Claude Code、Codex 及其他 MCP 客户端](docs/agent/MCP_SETUP_CN.md) | 通过 stdio 或带鉴权的网络传输连接，并使用最小权限 Agent Token。 |
| [自定义 Agent Gateway 集成](docs/agent/AGENT_QUICKSTART_CN.md) | 直接使用版本化 HTTP 契约、受限令牌、幂等键和可轮询的回测任务。 |

## 安全与许可

本地免登录仅用于回环地址开发环境，生产配置必须关闭。不得削弱租户隔离、JWT、管理员授权、幂等、审计和高风险操作显式确认。

KCPQ 使用 Apache License 2.0。QuantDinger 及原有声明归各自作者所有，详见 [LICENSE](LICENSE) 与上游项目。本工作区是衍生实现，不代表 Open Byte Inc. 官方产品。

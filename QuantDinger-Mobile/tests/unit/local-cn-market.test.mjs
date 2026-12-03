import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import v2 from '../../src/locales/v2.js'
import {
  cnMarketOf,
  filterCNStockItems,
  selectLocalSignalStrategies,
  summarizeLocalDailyBars
} from '../../src/utils/localCNMarket.js'

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')

test('local market summaries use actual daily bars and their previous close', () => {
  const summary = summarizeLocalDailyBars('600519.SH', [
    { time: 1767225600, close: 20, previous_close: 19.5, source: 'synthetic-demo-v1' },
    { time: 1767312000, date: '2026-01-02', close: 21, previous_close: 20, source: 'synthetic-demo-v1' }
  ])
  assert.equal(summary.market, 'CNStock')
  assert.equal(summary.symbol, '600519.SH')
  assert.equal(summary.price, 21)
  assert.ok(Math.abs(summary.changePercent - 5) < 1e-10)
  assert.equal(summary.date, '2026-01-02')
  assert.equal(summary.source, 'synthetic-demo-v1')
  assert.equal(summary.dataKind, 'synthetic')
  assert.equal(summarizeLocalDailyBars('000001.SZ', []), null)
  assert.equal(summarizeLocalDailyBars('000001.SZ', [{ close: 0 }]), null)
})

test('chart provenance preserves historical, synthetic and delayed observation labels', () => {
  const historical = summarizeLocalDailyBars('600001.SH', [
    { close: 10, source: 'akshare-eastmoney', data_kind: 'historical', date: '2026-11-13' }
  ])
  assert.equal(historical.dataKind, 'historical')
  assert.equal(historical.source, 'akshare-eastmoney')
  const mixed = summarizeLocalDailyBars('600001.SH', [
    { close: 10, source: 'synthetic-minute-fixture', data_kind: 'synthetic' },
    { close: 11, source: 'akshare-eastmoney', data_kind: 'historical' }
  ])
  assert.equal(mixed.dataKind, 'synthetic')
  assert.match(mixed.source, /synthetic-minute-fixture/)
  assert.match(mixed.source, /akshare-eastmoney/)
  const aggregated = summarizeLocalDailyBars('600001.SH', [
    { close: 10, source: 'provider, test-feed', data_kind: 'mixed', contains_synthetic: true }
  ])
  assert.equal(aggregated.dataKind, 'synthetic')
  const observed = summarizeLocalDailyBars('600001.SH', [
    { close: 12, source: 'dated-feed', data_kind: 'market_observation', delayed: true, observed_at: '2026-11-13T06:59:00Z' }
  ])
  assert.equal(observed.dataKind, 'market_observation')
  assert.equal(observed.delayed, true)
  assert.equal(observed.observedAt, '2026-11-13T06:59:00Z')
  assert.equal(summarizeLocalDailyBars('600001.SH', [{ close: 10 }]).dataKind, 'local')
})

test('CNStock filtering recognizes canonical contracts and rejects restored US and crypto assets', () => {
  const rows = [
    { market: 'CNStock', symbol: '600519.SH' },
    { market: 'USStock', symbol: 'MSFT' },
    { market: 'Crypto', symbol: 'BTC/USDT' },
    { marketplace_contract: { instruments: [{ instrument_id: 'CNStock:000001.SZ', market: 'CNStock' }] } }
  ]
  assert.deepEqual(filterCNStockItems(rows).map(item => item.symbol || 'contract'), ['600519.SH', 'contract'])
  assert.equal(cnMarketOf({ instrument_id: 'CNStock:830799.BJ' }), 'CNStock')
  assert.equal(cnMarketOf({ metadata: { strategy_manifest: { markets: ['CNStock'], universe: { instruments: [{ instrument_id: 'CNStock:600519.SH' }] } } } }), 'CNStock')
  assert.equal(cnMarketOf({ metadata: { last_run_config: { market_category: 'CNStock' } } }), 'CNStock')
})

test('home portfolio includes only running local CNStock signal strategies', () => {
  const rows = [
    { market: 'CNStock', status: 'running', execution_mode: 'signal' },
    { market: 'CNStock', status: 'running', execution_mode: 'live' },
    { market: 'CNStock', status: 'stopped', execution_mode: 'signal' },
    { market: 'USStock', status: 'running', execution_mode: 'signal' }
  ]
  assert.equal(selectLocalSignalStrategies(rows).length, 1)
})

test('mobile chart exposes local timeframes and keeps daily previous-close semantics', () => {
  const source = read('../../src/views/indicator/Chart.vue')
  assert.match(source, /form\.market\.toLowerCase\(\)==='cnstock'\?\['1m','3m','5m','15m','30m','1H','1D','1W'\]/)
  assert.match(source, /summarizeLocalDailyBars\(form\.symbol,chartData\.value\?\.candles,\{allowPreviousBarFallback:/)
  assert.match(source, /localDailySummary\.value\?\.changePercent/)
  assert.match(source, /v2\.strategy\.localDataDate/)
  assert.match(source, /class="market-provenance"/)
  assert.match(source, /localDailySummary\.source/)
  assert.match(source, /localDailySummary\.delayed/)
  assert.doesNotMatch(source, /\/market\/all\?asset_type=indicator/)
  const create = read('../../src/views/trading/CreateStrategy.vue')
  assert.match(create, /this\.marketCategory === 'CNStock'\) return \['1m', '3m', '5m', '15m', '30m', '1h', '1d', '1w'\]/)
  assert.match(create, /timeframe: this\.runtimeDraft\.timeframe \|\| '1d'/)
  for (const locale of ['zh-CN', 'en-US']) {
    const messages = read(`../../src/locales/${locale}.js`)
    assert.match(messages, /signal_sell: '(卖出信号|Sell signal)'/)
  }
})

test('mobile brand and local-market copy are KCPQ and explicitly non-real-time', () => {
  assert.match(read('../../index.html'), /<title>KCPQ<\/title>/)
  const manifest = JSON.parse(read('../../public/manifest.webmanifest'))
  assert.equal(manifest.name, 'KCPQ')
  assert.equal(manifest.short_name, 'KCPQ')
  for (const locale of Object.keys(v2)) {
    const messages = v2[locale]
    assert.match(messages.strategy.globalIndicesSubtitle, /非实时|非即時|not real-time|リアルタイム相場ではありません|실시간 시세가 아닙니다/)
    assert.ok(messages.strategy.localDataDate)
    for (const key of ['dataSynthetic', 'dataHistorical', 'dataObservation', 'dataLocal', 'dataDelayed']) {
      assert.ok(messages.strategy[key], `${locale} ${key}`)
    }
    assert.ok(messages.strategy.runningLocalScope)
    assert.ok(messages.strategy.localPortfolioEquity)
    assert.ok(messages.strategy.localStrategySources)
    assert.ok(messages.strategy.localSourcesEmpty)
    assert.ok(messages.strategy.configureSource)
  }
  for (const locale of ['zh-CN', 'zh-TW', 'en-US', 'ja-JP', 'ko-KR']) {
    assert.match(read(`../../src/locales/${locale}.js`), /app_name: 'KCPQ'/)
  }
})

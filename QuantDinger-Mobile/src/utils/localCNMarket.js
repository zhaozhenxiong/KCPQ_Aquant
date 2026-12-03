export const LOCAL_CN_MARKET_SYMBOLS = ['600519.SH', '000001.SZ', '830799.BJ']

const firstText = (...values) => values.find(value => typeof value === 'string' && value.trim())?.trim() || ''
const finiteNumber = value => value == null || value === '' || !Number.isFinite(Number(value)) ? null : Number(value)

export function cnMarketOf(item = {}) {
  const contract = item.metadata?.strategy_manifest || item.marketplace_contract || item.strategy_contract || {}
  const instrumentValue = (Array.isArray(contract.instruments) && contract.instruments[0])
    || (Array.isArray(contract.universe?.instruments) && contract.universe.instruments[0])
    || (Array.isArray(item.instruments) && item.instruments[0])
    || {}
  const instrument = typeof instrumentValue === 'string' ? { instrument_id: instrumentValue } : instrumentValue
  const instrumentId = firstText(item.instrument_id, instrument.instrument_id, contract.instrument_id)
  if (instrumentId.toUpperCase().startsWith('CNSTOCK:')) return 'CNStock'
  return firstText(
    item.market,
    item.asset_market,
    item.market_category,
    item.trading_config?.market,
    item.trading_config?.market_category,
    item.metadata?.last_run_config?.market_category,
    contract.market,
    contract.market_category,
    instrument.market,
    instrument.market_category
  )
}

export function isCNStockItem(item) {
  return cnMarketOf(item) === 'CNStock'
}

export function filterCNStockItems(items) {
  return (Array.isArray(items) ? items : []).filter(isCNStockItem)
}

export function selectLocalSignalStrategies(items) {
  return filterCNStockItems(items).filter(item => {
    const status = String(item.status || '').toLowerCase()
    const executionMode = String(item.execution_mode || item.trading_config?.execution_mode || 'signal').toLowerCase()
    return status === 'running' && executionMode === 'signal'
  })
}

function localBarDate(bar) {
  if (bar?.date) return String(bar.date).slice(0, 10)
  const value = bar?.time ?? bar?.timestamp
  if (typeof value === 'string' && Number.isNaN(Number(value))) return value.slice(0, 10)
  const timestamp = finiteNumber(value)
  if (timestamp == null) return ''
  const milliseconds = Math.abs(timestamp) < 1e12 ? timestamp * 1000 : timestamp
  const date = new Date(milliseconds)
  return Number.isNaN(date.getTime()) ? '' : date.toISOString().slice(0, 10)
}

export function summarizeLocalDailyBars(symbol, bars, { allowPreviousBarFallback = true } = {}) {
  if (!Array.isArray(bars) || !bars.length) return null
  const latest = bars.at(-1)
  const price = finiteNumber(latest?.close)
  if (!(price > 0)) return null
  const previousClose = finiteNumber(latest?.previous_close ?? latest?.previousClose)
    ?? (allowPreviousBarFallback ? finiteNumber(bars.at(-2)?.close) : null)
  const sources = [...new Set(bars.flatMap(bar => [bar.source, ...(Array.isArray(bar.sources) ? bar.sources : [])])
    .filter(source => typeof source === 'string' && source.trim()).map(source => source.trim()))]
  const synthetic = bars.some(bar => bar.data_kind === 'synthetic' || bar.contains_synthetic === true)
    || sources.some(source => source.toLowerCase().startsWith('synthetic'))
  let dataKind = 'local'
  if (synthetic) dataKind = 'synthetic'
  else if (latest.data_kind === 'market_observation' || latest.observed_at) dataKind = 'market_observation'
  else if (latest.data_kind === 'historical' || sources.some(source => source !== 'local')) dataKind = 'historical'
  return {
    market: 'CNStock',
    symbol,
    name: symbol,
    price,
    changePercent: previousClose > 0 ? (price / previousClose - 1) * 100 : null,
    date: localBarDate(latest),
    source: sources.join(', ') || 'local',
    dataKind,
    observedAt: latest.observed_at || '',
    delayed: latest.delayed === true
  }
}

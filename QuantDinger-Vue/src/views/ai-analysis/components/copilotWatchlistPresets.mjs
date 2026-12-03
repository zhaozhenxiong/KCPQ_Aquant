const MARKET_PRIORITY = ['CNStock']

const PRESETS = {
  CNStock: [
    { symbol: '600519.SH', name: '贵州茅台' },
    { symbol: '000001.SZ', name: '平安银行' },
    { symbol: '601318.SH', name: '中国平安' },
    { symbol: '600036.SH', name: '招商银行' },
    { symbol: '000858.SZ', name: '五粮液' },
    { symbol: '300750.SZ', name: '宁德时代' },
    { symbol: '688981.SH', name: '中芯国际' },
    { symbol: '830799.BJ', name: '艾融软件' },
    { symbol: '510300.SH', name: '沪深300ETF' }
  ]
}

export function sortCopilotMarkets (options = []) {
  return [...options].sort((left, right) => {
    const leftRank = MARKET_PRIORITY.indexOf(left && left.value)
    const rightRank = MARKET_PRIORITY.indexOf(right && right.value)
    const normalizedLeftRank = leftRank < 0 ? MARKET_PRIORITY.length : leftRank
    const normalizedRightRank = rightRank < 0 ? MARKET_PRIORITY.length : rightRank
    return normalizedLeftRank - normalizedRightRank
  })
}

export function filterCopilotSymbolsByMarket (items = [], markets = []) {
  const enabled = new Set(
    markets
      .map(item => typeof item === 'string' ? item : item && item.value)
      .filter(Boolean)
  )
  return (Array.isArray(items) ? items : []).filter(item => enabled.has(item && item.market))
}

export function watchlistPresetsForMarket (market) {
  return (PRESETS[market] || []).map(item => ({ ...item, market }))
}

export function mergeWatchlistSuggestions (market, liveSuggestions = [], limit = 10) {
  const merged = new Map()
  const suggestions = [
    ...watchlistPresetsForMarket(market),
    ...(Array.isArray(liveSuggestions) ? liveSuggestions : [])
  ]

  suggestions.forEach(item => {
    const symbol = String((item && item.symbol) || '').trim().toUpperCase()
    if (!symbol) return
    const key = `${market}:${symbol}`
    if (!merged.has(key)) merged.set(key, { ...item, market, symbol })
  })

  return Array.from(merged.values()).slice(0, limit)
}

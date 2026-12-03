import { getMarketModules } from '@/api/marketModules'

export const SUPPORTED_MARKETS = ['CNStock', 'USStock']

export const FALLBACK_MARKET_MODULES = [
  { key: 'CNStock', label: 'China Stocks', enabled: true, features: ['research', 'backtest'] },
  { key: 'USStock', label: 'US Stocks', enabled: true, features: ['research', 'backtest'] }
]

export function toMarketOption (module) {
  const key = module && (module.key || module.value)
  return {
    value: key,
    label: module.label || key,
    i18nKey: `dashboard.analysis.market.${key}`,
    module
  }
}

function supportedOptions (markets, include) {
  return markets
    .filter(market => market && market.enabled !== false)
    .filter(market => SUPPORTED_MARKETS.includes(market.key || market.value))
    .filter(market => {
      if (include.length === 0) return true
      const features = market.features || []
      return include.some(feature => features.includes(feature))
    })
    .map(toMarketOption)
}

export async function loadEnabledMarketOptions (opts = {}) {
  const include = Array.isArray(opts.includeFeatures) ? opts.includeFeatures : []
  const fallback = Array.isArray(opts.fallback) ? opts.fallback : FALLBACK_MARKET_MODULES
  try {
    const res = await getMarketModules()
    const markets = res && res.code === 1 && res.data && Array.isArray(res.data.markets)
      ? res.data.markets
      : fallback
    return supportedOptions(markets, include)
  } catch (e) {
    return supportedOptions(fallback, include)
  }
}

export function firstMarketValue (options, fallback = 'CNStock') {
  return options && options.length > 0 ? options[0].value : fallback
}

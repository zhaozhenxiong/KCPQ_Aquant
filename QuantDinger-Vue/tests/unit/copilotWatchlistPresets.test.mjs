import assert from 'node:assert/strict'
import test from 'node:test'

import {
  filterCopilotSymbolsByMarket,
  mergeWatchlistSuggestions,
  sortCopilotMarkets,
  watchlistPresetsForMarket
} from '../../src/views/ai-analysis/components/copilotWatchlistPresets.mjs'

test('CNStock is the first market in the add-watch flow', () => {
  const sorted = sortCopilotMarkets([
    { value: 'Crypto' },
    { value: 'Forex' },
    { value: 'CNStock' },
    { value: 'HKStock' }
  ])

  assert.deepEqual(sorted.map(item => item.value), ['CNStock', 'Crypto', 'Forex', 'HKStock'])
})

test('saved watchlist entries are restricted to enabled research markets', () => {
  const filtered = filterCopilotSymbolsByMarket([
    { market: 'USStock', symbol: 'MSFT' },
    { market: 'CNStock', symbol: '600519.SH' },
    { market: 'Crypto', symbol: 'BTC/USDT' }
  ], [{ value: 'CNStock' }])

  assert.deepEqual(filtered.map(item => item.symbol), ['600519.SH'])
  assert.deepEqual(filterCopilotSymbolsByMarket([{ market: 'CNStock', symbol: '600519.SH' }], []), [])
})

test('CNStock add-watch suggestions include Shanghai, Shenzhen, and Beijing symbols without an API response', () => {
  const presets = watchlistPresetsForMarket('CNStock')
  assert.deepEqual(presets.slice(0, 3).map(item => item.symbol), ['600519.SH', '000001.SZ', '601318.SH'])
  assert.ok(presets.some(item => item.symbol === '830799.BJ'))
  assert.ok(presets.every(item => item.market === 'CNStock'))
})

test('presets remain visible and duplicate live suggestions are removed', () => {
  const merged = mergeWatchlistSuggestions('CNStock', [
    { market: 'CNStock', symbol: '600519.SH', name: 'Duplicate name' },
    { market: 'CNStock', symbol: '000651.SZ', name: '格力电器' }
  ])

  assert.equal(merged.filter(item => item.symbol === '600519.SH').length, 1)
  assert.equal(merged[0].name, '贵州茅台')
  assert.ok(merged.some(item => item.symbol === '000651.SZ'))
})

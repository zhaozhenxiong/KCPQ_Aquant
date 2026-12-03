import assert from 'node:assert/strict'
import fs from 'node:fs'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const settingsPath = fileURLToPath(
  new URL('../../src/views/settings/index.vue', import.meta.url)
)
const source = fs.readFileSync(settingsPath, 'utf8')

test('market catalog exposes only CN and US equity counts', () => {
  assert.match(source, /settings\.marketCatalog\.marketOverview/)
  assert.match(source, /catalog-market-item/)
  assert.match(source, /\['CNStock', 'USStock'\]\.includes\(item\.market\)/)
  for (const legacyKey of ['ordinarySpot', 'ordinarySwap', 'tokenizedEquity', 'directEquity', 'stockPerpetual']) {
    assert.doesNotMatch(source, new RegExp(`settings\\.marketCatalog\\.${legacyKey}`))
  }
})

test('retired venue health and manual catalog sync stay removed', () => {
  for (const legacyUI of [
    'catalog-health-card',
    'catalog-summary-item',
    'catalog-failure-panel',
    'handleCatalogSync',
    'syncMarketCatalog',
    'catalogPollTimer'
  ]) {
    assert.doesNotMatch(source, new RegExp(legacyUI))
  }
})

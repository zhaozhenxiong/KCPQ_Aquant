import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const read = path => readFileSync(new URL(`../../${path}`, import.meta.url), 'utf8')

test('indicator chart exposes five calendar periods and validates restored panes', () => {
  const view = read('src/views/indicator-ide/index.vue')
  const toolbar = view.slice(view.indexOf('class="tf-group ide-tf-seg ide-tf-seg--chart"'), view.indexOf('class="tf-group ide-tf-seg ide-tf-seg--chart"') + 1600)
  assert.deepEqual([...toolbar.matchAll(/a-radio-button value="([^"]+)"/g)].map(match => match[1]), ['1D', '1W', '1mo', '3mo', '6mo'])
  assert.match(view, /hasOwnProperty\.call\(TF_MAX_DAYS, pane\.timeframe\)/)
  assert.match(view, /base\.timeframe = Object\.prototype\.hasOwnProperty\.call\(TF_MAX_DAYS, base\.timeframe\)/)
})

test('market navigation is public market data and old account URLs redirect', () => {
  const router = read('src/config/router.config.js')
  assert.match(router, /path: '\/broker-accounts',[\s\S]*?redirect: '\/market-overview'/)
  assert.match(router, /name: 'MarketOverview',[\s\S]*?permission: \['dashboard'\]/)
  assert.match(read('src/layouts/BasicLayout.vue'), /paths: \['\/market-overview'\]/)
  assert.match(read('src/api/cn-market.js'), /\/api\/kcpq\/data\/market-overview/)
})

test('market observation copy is localized and refresh stops when hidden', () => {
  const messages = read('src/locales/cn-market-overrides.js')
  assert.match(messages, /'en-US': en/)
  assert.match(messages, /'zh-CN'/)
  assert.match(read('src/locales/index.js'), /cnMarketMessages\[lang\]/)
  const view = read('src/views/market-overview/index.vue')
  assert.match(view, /deactivated \(\)[\s\S]*?clearTimeout/)
  assert.match(view, /isDarkTheme \(\).*\['dark', 'realdark'\]\.includes\(this\.navTheme\)/)
  assert.match(view, /item\.quote\.observed_at/)
  assert.match(view, /value == null/)
  assert.match(view, /aria-pressed="selectedCodes\.includes\(item\.code\)"/)
  assert.match(view, /--qd-surface/)
  assert.match(view, /index-sparkline/)
  assert.match(view, /key="comparison-chart" ref="chart"/)
  assert.match(view, /this\._chart\.getDom\(\) !== this\.\$refs\.chart/)
})

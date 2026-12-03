import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const read = path => readFileSync(new URL(`../../${path}`, import.meta.url), 'utf8')

test('KCPQ local data statistics and checkbox labels follow the workspace theme', () => {
  const view = read('src/views/local-data/index.vue')
  assert.match(view, /qd-workspace-page qd-page-frame/)
  assert.match(view, /theme-dark.*isDarkTheme/)
  assert.match(view, /ant-statistic-content,[\s\S]*ant-checkbox-wrapper \{ color: var\(--qd-text\)/)
})

test('KCPQ local data page is an authenticated admin route', () => {
  const router = read('src/config/router.config.js')
  assert.match(router, /path: '\/local-data'/)
  assert.match(router, /component: \(\) => import\('@\/views\/local-data'\)/)
  assert.match(router, /title: 'menu.localData'[^}]+permission: \['admin'\]/)
})

test('KCPQ local data UI uses versioned API client and localized copy', () => {
  const api = read('src/api/kcpq-data.js')
  assert.match(api, /\/api\/kcpq\/data\/status/)
  assert.match(api, /\/api\/kcpq\/data\/demo/)
  assert.match(api, /\/api\/kcpq\/data\/import/)
  const view = read('src/views/local-data/index.vue')
  assert.doesNotMatch(view, /Synthetic demo|合成样本已初始化/)
  assert.match(view, /kcpqData.syntheticNotice/)
  const locales = read('src/locales/index.js')
  assert.match(locales, /kcpqDataMessages\[defaultLang\]/)
  assert.match(locales, /kcpqDataMessages\[lang\]/)
})

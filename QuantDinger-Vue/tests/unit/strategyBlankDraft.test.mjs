import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const read = path => readFileSync(new URL(`../../${path}`, import.meta.url), 'utf8')

test('new strategy draft models stay empty until an explicit template load', () => {
  const workspace = read('src/views/strategy-ide/index.vue')
  const editor = read('src/views/strategy-ide/components/StrategyEditor.vue')

  assert.match(workspace, /const EMPTY_DRAFT_CODE = ''/)
  assert.match(workspace, /scriptCode: EMPTY_DRAFT_CODE/)
  assert.match(workspace, /createNewDraft[\s\S]*this\.scriptCode = EMPTY_DRAFT_CODE/)
  assert.match(workspace, /String\(source\.code \|\| ''\)/)

  assert.match(editor, /value: String\(this\.value \|\| ''\)/)
  assert.match(editor, /loadBlankTemplate[\s\S]*this\.setCode\(''\)/)
  assert.doesNotMatch(editor, /_getDefaultCode/)
  assert.doesNotMatch(editor, /My Custom Strategy/)
  assert.doesNotMatch(editor, /single_ma_regime/)
})

test('new portfolio drafts load the KNN Hyper default through the backend catalog', () => {
  const workspace = read('src/views/strategy-ide/index.vue')
  const editor = read('src/views/strategy-ide/components/StrategyEditor.vue')

  assert.match(workspace, /const DEFAULT_STRATEGY_TEMPLATE_KEY = 'strategy_v2_kh_knn60_multimodal40'/)
  assert.match(workspace, /currentAssetType: 'portfolio_strategy'/)
  assert.match(workspace, /editorInitialTemplateKey: DEFAULT_STRATEGY_TEMPLATE_KEY/)
  assert.match(workspace, /this\.currentAssetType === 'portfolio_strategy'\s*\? DEFAULT_STRATEGY_TEMPLATE_KEY\s*: ''/)
  assert.match(editor, /bootstrapTemplates[\s\S]*this\.applyInitialTemplateKey\(this\.initialTemplateKey/)
  assert.match(editor, /applyInitialTemplateKey[\s\S]*this\.loadTemplate\(key, \{ focusParams: true, resetParams: true \}\)/)

  assert.match(workspace, /applySource \(source\)[\s\S]*this\.editorInitialTemplateKey = ''/)
  assert.match(editor, /loadBlankTemplate[\s\S]*this\.setCode\(''\)/)
})

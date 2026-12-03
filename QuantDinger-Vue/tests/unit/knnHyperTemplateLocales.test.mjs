import assert from 'node:assert/strict'
import test from 'node:test'

import messages from '../../src/locales/lang/strategy-v2.js'

test('all KNN Hyper templates have localized titles and descriptions', () => {
  const prefix = 'trading-assistant.template.strategy_v2_kh_'
  const titles = Object.keys(messages['en-US']).filter(key => key.startsWith(prefix) && !key.endsWith('Desc'))

  assert.equal(titles.length, 25)
  for (const titleKey of titles) {
    const descriptionKey = `${titleKey}Desc`
    for (const locale of ['en-US', 'ar-SA', 'de-DE', 'fr-FR', 'ja-JP', 'ko-KR', 'ru-RU', 'th-TH', 'vi-VN', 'zh-CN', 'zh-TW']) {
      assert.equal(typeof messages[locale][titleKey], 'string', `${locale}:${titleKey}`)
      assert.ok(messages[locale][titleKey].trim(), `${locale}:${titleKey}`)
      assert.equal(typeof messages[locale][descriptionKey], 'string', `${locale}:${descriptionKey}`)
      assert.ok(messages[locale][descriptionKey].trim(), `${locale}:${descriptionKey}`)
    }
  }
  assert.match(messages['zh-CN'][`${prefix}knn60_multimodal40Desc`], /100% KNN/)
})

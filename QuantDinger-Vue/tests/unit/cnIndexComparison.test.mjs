import assert from 'node:assert/strict'
import test from 'node:test'
import { INDEX_COLORS, indexComparison } from '../../src/utils/cnIndexComparison.js'

const index = (code, rows) => ({ code, history: rows.map(([date, close]) => ({ date, close })) })

test('index overlays share a date and use relative returns across different point levels', () => {
  const result = indexComparison([
    index('a', [['2026-01-02', 100], ['2026-01-05', 110], ['2026-01-06', 121]]),
    index('b', [['2026-01-05', 1000], ['2026-01-06', 1050]])
  ])
  assert.equal(result.startDate, '2026-01-05')
  assert.deepEqual(result.dates, ['2026-01-05', '2026-01-06'])
  assert.equal(result.series[0].values[0], 0)
  assert.ok(Math.abs(result.series[0].values[1] - 10) < 1e-10)
  assert.ok(Math.abs(result.series[1].values[1] - 5) < 1e-10)
})

test('missing observations stay gaps and absent histories produce no fabricated series', () => {
  const result = indexComparison([
    index('a', [['2026-01-02', 100], ['2026-01-06', 120]]),
    index('b', [['2026-01-02', 100], ['2026-01-05', 105], ['2026-01-06', 110]]),
    index('empty', [])
  ])
  assert.equal(result.series.length, 2)
  assert.equal(result.series[0].values[1], null)
  assert.deepEqual(indexComparison([]), { dates: [], series: [], startDate: null })
  assert.equal(indexComparison([index('a', [['2026-01-02', 100]]), index('b', [['2026-01-05', 100]])]).series.length, 0)
})

test('calendar range clamps month end and invalid prices cannot become baselines', () => {
  const result = indexComparison([index('a', [['2024-02-28', 10], ['2024-02-29', 20], ['2024-03-01', null], ['2024-03-31', 40]])], 1)
  assert.deepEqual(result.dates, ['2024-02-29', '2024-03-31'])
  assert.equal(result.series[0].values[1], 100)
})

test('comparison lines remain distinguishable against both workspace surfaces', () => {
  const luminance = color => {
    const channels = [1, 3, 5].map(offset => parseInt(color.slice(offset, offset + 2), 16) / 255)
    const linear = channels.map(value => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4)
    return linear[0] * 0.2126 + linear[1] * 0.7152 + linear[2] * 0.0722
  }
  for (const color of INDEX_COLORS) {
    const value = luminance(color)
    assert.ok(1.05 / (value + 0.05) >= 3)
    assert.ok((value + 0.05) / (luminance('#171717') + 0.05) >= 3)
  }
})

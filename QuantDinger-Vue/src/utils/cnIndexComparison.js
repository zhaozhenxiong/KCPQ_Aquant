export const INDEX_COLORS = ['#68a044', '#4b88c7', '#b68b36', '#9d78ce', '#3e9d9b', '#c9775e', '#b66c9f', '#7a91aa']

export function indexComparison (indices, months = 3) {
  const histories = indices.map(item => ({
    code: item.code,
    prices: new Map((item.history || []).filter(row => Number.isFinite(row.close) && row.close > 0).map(row => [row.date, row.close]))
  })).filter(item => item.prices.size > 0)
  const allDates = [...new Set(histories.flatMap(item => [...item.prices.keys()]))].sort()
  if (!allDates.length) return { dates: [], series: [], startDate: null }
  const end = new Date(`${allDates[allDates.length - 1]}T00:00:00Z`)
  const start = new Date(Date.UTC(end.getUTCFullYear(), end.getUTCMonth() - months, 1))
  const monthEnd = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + 1, 0)).getUTCDate()
  start.setUTCDate(Math.min(end.getUTCDate(), monthEnd))
  const cutoff = start.toISOString().slice(0, 10)
  const windowDates = allDates.filter(day => day >= cutoff)
  const startDate = windowDates.find(day => histories.every(item => item.prices.has(day)))
  if (!startDate) return { dates: [], series: [], startDate: null }
  const dates = windowDates.filter(day => day >= startDate)
  return {
    dates,
    startDate,
    series: histories.map(item => ({
      code: item.code,
      values: dates.map(day => item.prices.has(day) ? (item.prices.get(day) / item.prices.get(startDate) - 1) * 100 : null)
    }))
  }
}

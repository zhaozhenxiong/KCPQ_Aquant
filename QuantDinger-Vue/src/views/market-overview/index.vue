<template>
  <div class="market-overview qd-workspace-page qd-page-frame" :class="{ 'theme-dark': isDarkTheme }">
    <header class="market-heading">
      <div><h1>{{ $t('marketOverview.title') }}</h1><p>{{ $t('marketOverview.source') }}</p></div>
      <div class="heading-actions">
        <span class="session-state"><a-icon :type="overview.market_state === 'open' ? 'clock-circle' : 'pause-circle'" />{{ $t('marketOverview.' + (overview.market_state || 'closed')) }}</span>
        <a-button size="small" :loading="loading" @click="refresh"><a-icon type="reload" /> {{ $t('marketOverview.refresh') }}</a-button>
      </div>
    </header>
    <a-alert v-if="error" type="warning" show-icon :message="error" class="market-message" />
    <a-spin v-if="!indices.length && !error" :spinning="true" :tip="$t('marketOverview.collecting')" class="initial-loading" />

    <div class="index-grid">
      <button
        v-for="item in indices"
        :key="item.code"
        type="button"
        class="index-card"
        :class="{ selected: selectedCodes.includes(item.code) }"
        :aria-pressed="selectedCodes.includes(item.code)"
        :style="{ '--index-color': indexColor(item.code) }"
        @click="toggleIndex(item.code)">
        <span class="index-name"><span>{{ indexName(item) }}</span><a-icon :type="selectedCodes.includes(item.code) ? 'check-circle' : 'plus-circle'" /></span>
        <small class="index-code">{{ item.code }}</small>
        <div class="quote-line"><strong>{{ number(quoteValue(item, 'last')) }}</strong><span :class="movement(quoteValue(item, 'changePercent'))">{{ percent(quoteValue(item, 'changePercent'), false) }}</span></div>
        <div :ref="'spark-' + item.code" class="index-sparkline" aria-hidden="true" />
        <small class="observation-time">{{ dateTime(item.quote && item.quote.observed_at) }}</small>
        <small v-if="!item.quote" class="cached-label">{{ $t('marketOverview.unavailable') }}</small>
        <small v-else-if="item.stale || item.quote_error" class="cached-label">{{ $t('marketOverview.cached') }}</small>
      </button>
    </div>

    <section v-if="indices.length" class="market-panel comparison-panel">
      <div class="panel-heading comparison-heading">
        <div><h2>{{ $t('marketOverview.comparison') }}</h2><p>{{ $t('marketOverview.comparisonBasis') }}</p></div>
        <a-radio-group v-model="rangeMonths" size="small" button-style="solid" :aria-label="$t('marketOverview.range')">
          <a-radio-button v-for="range in ranges" :key="range.months" :value="range.months">{{ range.label }}</a-radio-button>
        </a-radio-group>
      </div>
      <div v-if="comparedIndices.length" key="comparison-legend" class="comparison-legend">
        <button
          v-for="item in comparedIndices"
          :key="item.code"
          type="button"
          :class="{ focused: selectedCode === item.code }"
          :style="{ '--index-color': indexColor(item.code) }"
          @click="selectedCode = item.code">{{ indexName(item) }}</button>
      </div>
      <div key="comparison-chart" ref="chart" class="index-chart" role="img" :aria-label="$t('marketOverview.chartLabel', { names: comparedIndices.map(indexName).join(', ') })" />
      <div v-if="!comparison.series.length" key="comparison-empty" class="chart-empty">{{ $t('marketOverview.chooseIndices') }}</div>
      <p class="source-time">{{ $t('marketOverview.baseDate') }} {{ comparison.startDate || '—' }} · {{ $t('marketOverview.history') }}</p>
      <p v-if="missingHistory" class="cached-label">{{ $t('marketOverview.missingHistory') }}</p>
    </section>

    <section v-if="selected" class="market-panel features-panel">
      <div class="panel-heading"><h2>{{ indexName(selected) }} · {{ $t('marketOverview.features') }}</h2><span>{{ $t('marketOverview.observedAt') }} {{ dateTime(selected.quote && selected.quote.observed_at) }}</span></div>
      <dl class="feature-list"><div v-for="key in featureKeys" :key="key"><dt>{{ $t('marketOverview.' + key) }}</dt><dd :class="key.startsWith('return_') || key === 'opening_gap' ? movement(selected.features[key]) : ''">{{ percent(selected.features[key]) }}</dd></div></dl>
      <p class="feature-note">{{ $t('marketOverview.featureBasis') }}</p>
    </section>

    <section class="market-panel references-panel">
      <h2>{{ $t('marketOverview.references') }}</h2>
      <p class="feature-note">{{ $t('marketOverview.referenceNote') }}</p>
      <div class="reference-table-wrap">
        <table v-if="references.length" class="reference-table">
          <thead><tr><th>{{ $t('marketOverview.factor') }}</th><th>{{ $t('marketOverview.value') }}</th><th>{{ $t('marketOverview.session') }}</th><th>{{ $t('marketOverview.availableAt') }}</th></tr></thead>
          <tbody><tr v-for="row in references" :key="row.factor_id"><td>{{ $t('marketOverview.' + row.factor_id) }}</td><td>{{ referenceValue(row) }}</td><td>{{ row.session_date }}</td><td>{{ dateTime(row.available_at) }}</td></tr></tbody>
        </table>
        <p v-else class="feature-note">{{ $t('marketOverview.noReferences') }}</p>
      </div>
    </section>
  </div>
</template>

<script>
import * as echarts from 'echarts'
import { baseMixin } from '@/store/app-mixin'
import { getCnMarketOverview } from '@/api/cn-market'
import { INDEX_COLORS, indexComparison } from '@/utils/cnIndexComparison'

export default {
  name: 'MarketOverview',
  mixins: [baseMixin],
  data () {
    return {
      overview: { indices: [], references: [], market_state: 'closed' },
      selectedCodes: ['sh000001', 'sh000300'],
      selectedCode: 'sh000001',
      rangeMonths: 3,
      ranges: [{ months: 1, label: '1M' }, { months: 3, label: '3M' }, { months: 6, label: '6M' }, { months: 12, label: '1Y' }],
      loading: false,
      error: '',
      featureKeys: ['return_5d', 'return_20d', 'volatility_20d', 'ma20_deviation', 'amplitude', 'opening_gap']
    }
  },
  computed: {
    isDarkTheme () { return ['dark', 'realdark'].includes(this.navTheme) },
    indices () { return this.overview.indices || [] },
    references () { return this.overview.references || [] },
    comparedIndices () { return this.indices.filter(item => this.selectedCodes.includes(item.code)) },
    selected () { return this.comparedIndices.find(item => item.code === this.selectedCode) || this.comparedIndices[0] },
    comparison () { return indexComparison(this.comparedIndices, this.rangeMonths) },
    missingHistory () { return this.comparedIndices.some(item => !item.history.length || item.history_error) }
  },
  watch: {
    comparison () { this.$nextTick(this.renderCharts) },
    isDarkTheme () { this.$nextTick(this.renderCharts) },
    '$i18n.locale' () { this.$nextTick(this.renderCharts) }
  },
  mounted () {
    this._active = true
    this._sparklines = new Map()
    this.refresh()
    this._resizeObserver = new ResizeObserver(this.resizeCharts)
    this._resizeObserver.observe(this.$el)
  },
  activated () {
    this._active = true
    this.refresh()
    this.$nextTick(this.renderCharts)
  },
  deactivated () {
    this._active = false
    clearTimeout(this._refreshTimer)
  },
  beforeDestroy () {
    this._active = false
    clearTimeout(this._refreshTimer)
    this._resizeObserver.disconnect()
    if (this._chart) this._chart.dispose()
    for (const chart of this._sparklines.values()) chart.dispose()
  },
  methods: {
    async refresh () {
      if (this.loading || !this._active) return
      clearTimeout(this._refreshTimer)
      this.loading = true
      try {
        const result = await getCnMarketOverview()
        if (!this._active) return
        if (result.code !== 1) throw new Error('Market snapshot unavailable')
        this.overview = result.data
        this.error = result.data.refresh_error ? this.$t('marketOverview.failed') : ''
        this.$nextTick(this.renderCharts)
      } catch (_) {
        if (this._active) this.error = this.$t('marketOverview.failed')
      } finally {
        this.loading = false
        if (this._active) this._refreshTimer = setTimeout(this.refresh, this.overview.refreshing ? 3000 : 30000)
      }
    },
    toggleIndex (code) {
      if (this.selectedCodes.includes(code)) {
        this.selectedCodes = this.selectedCodes.filter(item => item !== code)
        if (this.selectedCode === code) this.selectedCode = this.selectedCodes[0] || ''
      } else {
        this.selectedCodes = [...this.selectedCodes, code]
        this.selectedCode = code
      }
    },
    indexName (item) { return this.$i18n.locale.startsWith('zh') ? item.name_cn : item.name_en },
    indexColor (code) { return INDEX_COLORS[Math.max(0, this.indices.findIndex(item => item.code === code)) % INDEX_COLORS.length] },
    quoteValue (item, key) { return item.quote ? item.quote[key] : null },
    number (value) { return value == null || !Number.isFinite(Number(value)) ? '—' : Number(value).toLocaleString(this.$i18n.locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) },
    percent (value, ratio = true) {
      if (value == null || !Number.isFinite(Number(value))) return '—'
      const result = Number(value) * (ratio ? 100 : 1)
      return `${result > 0 ? '+' : ''}${result.toFixed(2)}%`
    },
    movement (value) { return value == null ? '' : Number(value) > 0 ? 'rising' : Number(value) < 0 ? 'falling' : '' },
    dateTime (value) { return value ? new Date(value).toLocaleString(this.$i18n.locale, { timeZone: 'Asia/Shanghai', hour12: false }) : '—' },
    referenceValue (row) { return row.factor_id.includes('vix') ? this.number(row.value) : this.percent(row.value) },
    resizeCharts () {
      if (!this._active) return
      if (this._chart) this._chart.resize()
      for (const chart of this._sparklines.values()) chart.resize()
    },
    renderCharts () {
      if (!this._active || !this._sparklines) return
      this.renderComparison()
      for (const item of this.indices) {
        const element = this.$refs['spark-' + item.code]?.[0]
        if (!element) continue
        if (!this._sparklines.has(item.code)) this._sparklines.set(item.code, echarts.init(element))
        const rows = (item.history || []).slice(-60)
        this._sparklines.get(item.code).setOption({
          animation: false,
          grid: { left: 0, right: 0, top: 5, bottom: 3 },
          xAxis: { type: 'category', show: false, data: rows.map(row => row.date), boundaryGap: false },
          yAxis: { type: 'value', show: false, scale: true },
          series: [{
            type: 'line',
            data: rows.map(row => row.close),
            showSymbol: false,
            silent: true,
            lineStyle: { color: this.indexColor(item.code), width: 1.5 },
            areaStyle: { color: this.indexColor(item.code), opacity: 0.055 }
          }]
        }, true)
      }
      this.resizeCharts()
    },
    renderComparison () {
      if (!this.$refs.chart) return
      if (this._chart && this._chart.getDom() !== this.$refs.chart) {
        this._chart.dispose()
        this._chart = null
      }
      if (!this._chart) this._chart = echarts.init(this.$refs.chart)
      const style = getComputedStyle(this.$el)
      const muted = style.getPropertyValue('--qd-text-secondary').trim()
      const line = style.getPropertyValue('--qd-border').trim()
      this._chart.setOption({
        animation: false,
        tooltip: { trigger: 'axis', backgroundColor: style.getPropertyValue('--qd-surface').trim(), borderColor: line, textStyle: { color: style.getPropertyValue('--qd-text').trim() }, valueFormatter: value => this.percent(value, false) },
        grid: { left: 58, right: 22, top: 24, bottom: 38 },
        xAxis: { type: 'category', data: this.comparison.dates, axisLabel: { color: muted }, axisLine: { lineStyle: { color: line } }, axisTick: { show: false }, boundaryGap: false },
        yAxis: { type: 'value', scale: true, axisLabel: { color: muted, formatter: value => `${value}%` }, splitLine: { lineStyle: { color: line, type: 'dashed' } } },
        series: this.comparison.series.map(series => ({
          name: this.indexName(this.indices.find(item => item.code === series.code)),
          type: 'line',
          data: series.values,
          connectNulls: false,
          showSymbol: false,
          lineStyle: { color: this.indexColor(series.code), width: 2 },
          itemStyle: { color: this.indexColor(series.code) }
        }))
      }, true)
    }
  }
}
</script>

<style scoped lang="less">
.market-overview { padding: 20px; color: var(--qd-text); }
.market-heading, .heading-actions, .panel-heading { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.market-heading { margin-bottom: 18px; flex-wrap: wrap; }
h1 { font-size: 22px; font-weight: 600; color: inherit; margin: 0 0 6px; }
h2 { font-size: 14px; font-weight: 600; color: inherit; margin: 0; }
.market-heading p, .source-time, .panel-heading > span { color: var(--qd-text-secondary); font-size: 11px; margin: 0; }
.session-state { display: flex; align-items: center; gap: 6px; color: var(--qd-text-secondary); font-size: 11px; white-space: nowrap; }
.heading-actions ::v-deep .ant-btn { background: var(--qd-surface-subtle); color: var(--qd-text); border-color: var(--qd-border); }
.comparison-heading ::v-deep .ant-radio-button-wrapper { background: var(--qd-surface-subtle); color: var(--qd-text-secondary); border-color: var(--qd-border); border-radius: 0; }
.comparison-heading ::v-deep .ant-radio-button-wrapper:first-child { border-radius: 6px 0 0 6px; }
.comparison-heading ::v-deep .ant-radio-button-wrapper:last-child { border-radius: 0 6px 6px 0; }
.comparison-heading ::v-deep .ant-radio-button-wrapper::before { background: var(--qd-border); }
.comparison-heading ::v-deep .ant-radio-button-wrapper-checked { background: var(--primary-color); border-color: var(--primary-color); color: #111; }
.market-message { margin-bottom: 16px; }
.initial-loading { display: block; padding: 70px 0; }
.index-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-bottom: 16px; }
.index-card { text-align: left; border: 1px solid var(--qd-border); border-radius: var(--qd-radius-sm); padding: 13px; background: var(--qd-surface); color: inherit; cursor: pointer; min-width: 0; transition: border-color .15s, background .15s; }
.index-card:hover { background: var(--qd-surface-hover); }
.index-card.selected { border-color: var(--index-color); }
.index-card:focus-visible, .comparison-legend button:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
.index-name { display: flex; justify-content: space-between; align-items: center; gap: 8px; font-size: 12px; font-weight: 500; }
.index-name .anticon { color: var(--qd-text-muted); }
.selected .index-name .anticon { color: var(--index-color); }
.index-code { display: block; color: var(--qd-text-muted); font-size: 10px; margin-top: 3px; }
.quote-line { display: flex; align-items: baseline; justify-content: space-between; gap: 7px; margin-top: 9px; font-variant-numeric: tabular-nums; flex-wrap: wrap; }
.quote-line strong { font-size: 23px; font-weight: 600; line-height: 1.2; }
.quote-line > span { font-size: 11px; }
.index-sparkline { height: 40px; margin: 5px 0; }
.observation-time { display: block; color: var(--qd-text-muted); font-size: 9px; }
.cached-label { display: block; font-size: 10px; color: #c7a15b; margin-top: 4px; }
.rising { color: #ed6874; }
.falling { color: #24b68b; }
.market-panel { position: relative; border: 1px solid var(--qd-border); border-radius: var(--qd-radius-sm); background: var(--qd-surface); padding: 18px; margin-bottom: 16px; min-width: 0; }
.comparison-heading { align-items: flex-start; flex-wrap: wrap; }
.comparison-heading p { color: var(--qd-text-secondary); font-size: 11px; margin: 5px 0 0; }
.comparison-legend { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 15px; }
.comparison-legend button { padding: 3px 9px; background: transparent; border: 1px solid transparent; border-bottom: 2px solid var(--index-color); border-radius: 3px; color: var(--qd-text-secondary); font-size: 11px; cursor: pointer; }
.comparison-legend button.focused { background: var(--qd-surface-subtle); color: var(--qd-text); }
.index-chart { height: 310px; }
.chart-empty { position: absolute; top: 50%; left: 10px; right: 10px; text-align: center; color: var(--qd-text-secondary); pointer-events: none; }
.feature-list { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); margin: 18px 0 0; }
.feature-list > div { border-left: 1px solid var(--qd-border); padding: 0 12px; }
.feature-list > div:first-child { border-left: 0; padding-left: 0; }
.feature-list dt { font-size: 10px; color: var(--qd-text-secondary); margin-bottom: 8px; }
.feature-list dd { font-size: 19px; margin: 0; font-variant-numeric: tabular-nums; white-space: nowrap; }
.feature-note { color: var(--qd-text-secondary); font-size: 11px; line-height: 1.6; margin: 12px 0 0; }
.reference-table-wrap { overflow-x: auto; }
.reference-table { width: 100%; border-collapse: collapse; font-size: 11px; margin-top: 14px; }
.reference-table th { color: var(--qd-text-secondary); font-weight: 500; }
.reference-table th, .reference-table td { padding: 10px 8px; text-align: left; border-bottom: 1px solid var(--qd-border); white-space: nowrap; }
.reference-table td:nth-child(2) { font-variant-numeric: tabular-nums; }
@media (max-width: 1100px) { .feature-list { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 18px 0; } .feature-list > div:nth-child(4) { border-left: 0; padding-left: 0; } }
@media (max-width: 760px) { .index-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 560px) { .market-overview { padding: 12px; } .index-card { padding: 11px; } .quote-line strong { font-size: 21px; } .market-panel { padding: 13px; } .heading-actions { width: 100%; } .panel-heading { flex-wrap: wrap; gap: 8px; } .feature-list { grid-template-columns: repeat(2, minmax(0, 1fr)); } .feature-list > div { border-left: 0; padding-left: 0; } .index-chart { height: 275px; } }
</style>

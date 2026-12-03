<template>
  <div class="kcpq-data-page qd-workspace-page qd-page-frame" :class="{ 'theme-dark': isDarkTheme }">
    <a-card :title="$t('kcpqData.title')" :bordered="false">
      <p>{{ $t('kcpqData.description') }}</p>
      <a-radio-group v-model="dataProfile" class="action-row" @change="profileChanged">
        <a-radio-button value="production">{{ $t('kcpqData.production') }}</a-radio-button>
        <a-radio-button value="acceptance">{{ $t('kcpqData.acceptance') }}</a-radio-button>
      </a-radio-group>
      <a-alert type="info" show-icon :message="$t(dataProfile === 'production' ? 'kcpqData.productionNotice' : 'kcpqData.syntheticNotice')" />

      <p v-if="dataProfile === 'production'">{{ $t('kcpqData.listingSummary', { listed: status.listed_symbol_count || 0, delisted: status.delisted_symbol_count || 0, unverified: status.unverified_symbol_count || 0 }) }}</p>
      <a-row :gutter="16" class="summary-row">
        <a-col :span="6"><a-statistic :title="$t('kcpqData.mode')" :value="status.mode || 'local'" /></a-col>
        <a-col :span="6"><a-statistic :title="$t('kcpqData.symbols')" :value="status.symbol_count || 0" /></a-col>
        <a-col :span="6"><a-statistic :title="$t('kcpqData.bars')" :value="status.bar_count || 0" /></a-col>
        <a-col :span="6"><a-statistic :title="$t('kcpqData.importRuns')" :value="status.import_run_count || 0" /></a-col>
      </a-row>

      <a-form v-if="dataProfile === 'acceptance'" layout="inline" class="action-row">
        <a-form-item :label="$t('kcpqData.days')">
          <a-input-number v-model="days" :min="20" :max="500" />
        </a-form-item>
        <a-form-item :label="$t('kcpqData.endDate')">
          <a-input v-model="endDate" placeholder="YYYY-MM-DD" />
        </a-form-item>
        <a-form-item>
          <a-button type="primary" :loading="saving" @click="initialize">{{ $t('kcpqData.initialize') }}</a-button>
        </a-form-item>
        <a-form-item>
          <a-button :loading="loading" @click="load">{{ $t('kcpqData.refresh') }}</a-button>
        </a-form-item>
      </a-form>

      <a-form v-if="dataProfile === 'acceptance'" layout="inline" class="action-row">
        <a-form-item :label="$t('kcpqData.csv')">
          <input type="file" accept=".csv,text/csv" @change="fileChanged" />
        </a-form-item>
        <a-form-item :label="$t('kcpqData.symbol')">
          <a-input v-model="symbol" placeholder="600519.SH" />
        </a-form-item>
        <a-form-item>
          <a-button :loading="saving" @click="importCSV">{{ $t('kcpqData.import') }}</a-button>
        </a-form-item>
      </a-form>

      <a-form layout="inline" class="action-row">
        <a-form-item :label="$t('kcpqData.onlineSymbols')">
          <a-input v-model="onlineSymbols" placeholder="600000.SH,000001.SZ" />
        </a-form-item>
        <a-form-item :label="$t('kcpqData.start')"><a-input v-model="startDate" placeholder="YYYY-MM-DD" /></a-form-item>
        <a-form-item :label="$t('kcpqData.end')"><a-input v-model="onlineEndDate" placeholder="YYYY-MM-DD" /></a-form-item>
        <a-form-item :label="$t('kcpqData.timeframe')">
          <a-select v-model="timeframe" style="width: 90px">
            <a-select-option v-for="value in importTimeframes" :key="value" :value="value">{{ value }}</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item><a-checkbox v-model="incremental">{{ $t('kcpqData.incremental') }}</a-checkbox></a-form-item>
        <a-form-item><a-button :loading="saving" @click="startOnline">{{ $t('kcpqData.onlineImport') }}</a-button></a-form-item>
      </a-form>
      <div v-if="dataProfile === 'production'" class="action-row">
        <a-button type="primary" :loading="saving" @click="startMainboard(false)">{{ $t('kcpqData.buildMainboard') }}</a-button>
        <a-button :loading="saving" @click="startMainboard(true)">{{ $t('kcpqData.updateMainboard') }}</a-button>
        <a-button :loading="loading" @click="load">{{ $t('kcpqData.refresh') }}</a-button>
        <a-button @click="loadCurrentJob">{{ $t('kcpqData.currentJob') }}</a-button>
        <a-button :loading="saving" @click="enableDailyUpdates">{{ $t('kcpqData.enableUpdates') }}</a-button>
        <a-button :loading="saving" @click="captureReferences">{{ $t('kcpqData.captureReferences') }}</a-button>
      </div>
      <div v-if="dataProfile === 'production' && referenceStatus.job" class="action-row">
        <p>{{ $t('kcpqData.referenceStatus') }} #{{ referenceStatus.job.id }} · {{ referenceStatus.job.status }} · {{ $t('kcpqData.referenceCount', { count: referenceStatus.factors.length }) }}</p>
        <a-alert type="info" show-icon :message="$t('kcpqData.referenceNotice')" />
      </div>
      <a-alert type="info" show-icon :message="$t('kcpqData.onlineNotice')" />
      <div v-if="job" class="action-row">
        <p>{{ $t('kcpqData.jobStatus') }} #{{ job.id }} · {{ job.status }}</p>
        <p v-if="job.progress">{{ $t('kcpqData.fullProgress', job.progress) }}</p>
        <a-button v-if="hasRetryableItems" :loading="saving" @click="retryOnline">{{ $t('kcpqData.retryFailed') }}</a-button>
        <a-table row-key="symbol" :columns="jobColumns" :data-source="job.items || []" :pagination="false" />
        <a-pagination v-if="job.progress && job.progress.total > 100" :current="jobPage" :page-size="100" :total="job.progress.total + 1" @change="jobPageChanged" />
      </div>

      <a-table
        row-key="symbol"
        :columns="columns"
        :data-source="status.symbols || []"
        :loading="loading"
        :pagination="false"
        :locale="{ emptyText: $t('kcpqData.empty') }"
      />
      <a-pagination v-if="status.symbol_count > 50 && dataProfile === 'production'" :current="coveragePage" :page-size="50" :total="status.symbol_count" @change="coveragePageChanged" />
    </a-card>
  </div>
</template>

<script>
import { mapState } from 'vuex'
import { getLocalCNDataStatus, importLocalCNCSV, initializeLocalCNDemo, startLocalCNOnlineImport, getLocalCNImportJob, getLatestCNImportJob, retryLocalCNImportJob, saveCNUpdateSchedule, getCNReferenceStatus, syncCNReferences } from '@/api/kcpq-data'

export default {
  name: 'LocalCNData',
  data () {
    return {
      status: {},
      dataProfile: 'production',
      coveragePage: 1,
      jobPage: 1,
      days: 160,
      endDate: '',
      symbol: '',
      onlineSymbols: '',
      startDate: '2015-01-01',
      onlineEndDate: '',
      timeframe: '1d',
      incremental: true,
      importTimeframes: ['1d', '1m', '5m', '15m', '30m', '1h'],
      job: null,
      pollTimer: null,
      referenceStatus: { job: null, factors: [] },
      referenceTimer: null,
      importRequest: null,
      file: null,
      loading: false,
      saving: false
    }
  },
  computed: {
    ...mapState({ navTheme: state => state.app.theme }),
    isDarkTheme () {
      return ['dark', 'realdark'].includes(this.navTheme)
    },
    columns () {
      return [
        { title: this.$t('kcpqData.symbolColumn'), dataIndex: 'symbol' },
        { title: this.$t('kcpqData.name'), dataIndex: 'name' },
        { title: this.$t('kcpqData.board'), dataIndex: 'board' },
        { title: this.$t('kcpqData.listingStatus'), key: 'listing', customRender: (_, row) => this.$t(`kcpqData.listing_${row.listing_status || 'unverified'}`) },
        { title: this.$t('kcpqData.bars'), dataIndex: 'bars' },
        { title: this.$t('kcpqData.start'), dataIndex: 'start_date' },
        { title: this.$t('kcpqData.end'), dataIndex: 'end_date' },
        { title: this.$t('kcpqData.source'), dataIndex: 'source' },
        { title: this.$t('kcpqData.missingSessions'), key: 'missing', customRender: (_, row) => row.coverage_state === 'gap_audit_required' ? this.$t('kcpqData.gapsUnverified') : (row.missing_sessions || []).length },
        { title: this.$t('kcpqData.timeframe'), key: 'timeframes', customRender: (_, row) => Object.entries(row.timeframes || {}).map(([key, value]) => `${key} (${value.bars})`).join(', ') }
      ]
    },
    hasRetryableItems () {
      return ['failed', 'partial'].includes(this.job?.status) && (Number(this.job?.progress?.failed) > 0 || Number(this.job?.progress?.partial) > 0 || (this.job?.items || []).some(item => ['failed', 'partial'].includes(item.status)))
    },
    jobColumns () {
      return [
        { title: this.$t('kcpqData.symbolColumn'), dataIndex: 'symbol' },
        { title: this.$t('kcpqData.jobStatus'), dataIndex: 'status' },
        { title: this.$t('kcpqData.inserted'), key: 'inserted', customRender: (_, row) => row.report_json?.inserted || 0 },
        { title: this.$t('kcpqData.updated'), key: 'updated', customRender: (_, row) => row.report_json?.updated || 0 },
        { title: this.$t('kcpqData.skipped'), key: 'skipped', customRender: (_, row) => row.report_json?.skipped || 0 },
        { title: this.$t('kcpqData.errors'), key: 'errors', customRender: (_, row) => row.report_json?.error || (row.report_json?.availability_state ? this.$t(row.report_json.availability_state === 'outside_exchange_listing_interval' ? 'kcpqData.exchangeInterval' : 'kcpqData.outsideInterval') : '') || (row.report_json?.rejected || []).map(item => `${item.row} ${item.reason}`).join(', ') }
      ]
    }
  },
  created () {
    this.load()
  },
  beforeDestroy () {
    clearTimeout(this.pollTimer)
    clearTimeout(this.referenceTimer)
  },
  methods: {
    profileChanged () { this.coveragePage = 1; this.job = null; clearTimeout(this.pollTimer); this.load() },
    coveragePageChanged (page) { this.coveragePage = page; this.load() },
    jobPageChanged (page) { this.jobPage = page; this.pollJob(this.job.id) },
    async loadCurrentJob () {
      try {
        const response = await getLatestCNImportJob(this.dataProfile)
        if (response.data) {
          this.jobPage = 1
          await this.pollJob(response.data.id)
        }
      } catch (error) {
        this.$message.error(error.backendMessage || this.$t('kcpqData.loadFailed'))
      }
    },
    async startMainboard (incremental) {
      this.saving = true
      try {
        const response = await startLocalCNOnlineImport({
          universe_scope: 'cn_mainboard', data_profile: 'production',
          mode: incremental ? 'incremental' : 'backfill', timeframe: this.timeframe,
          start_date: this.startDate, end_date: this.onlineEndDate,
          idempotency_key: globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`
        })
        this.jobPage = 1
        await this.pollJob(response.data.job_id)
      } catch (error) {
        this.$message.error(error.backendMessage || this.$t('kcpqData.loadFailed'))
      } finally { this.saving = false }
    },
    async enableDailyUpdates () {
      this.saving = true
      try {
        for (const localTime of ['18:30', '21:30']) {
          await saveCNUpdateSchedule({ name: `mainboard-daily-${localTime.replace(':', '')}`,
            universe_scope: 'cn_mainboard', timeframe: '1d', start_date: this.startDate,
            end_date: this.onlineEndDate, local_time: localTime, enabled: true })
        }
        await saveCNUpdateSchedule({ name: 'mainboard-minute-1610', universe_scope: 'cn_mainboard', timeframe: '5m', start_date: this.onlineEndDate, end_date: this.onlineEndDate, local_time: '16:10', enabled: true })
        await saveCNUpdateSchedule({ name: 'mainboard-weekend-repair', universe_scope: 'cn_mainboard', timeframe: '1d', mode: 'repair', start_date: this.startDate, end_date: this.onlineEndDate, local_time: '03:00', weekdays: [6], enabled: true })
        this.$message.success(this.$t('kcpqData.updatesEnabled'))
      } catch (error) {
        this.$message.error(error.backendMessage || this.$t('kcpqData.loadFailed'))
      } finally { this.saving = false }
    },
    async captureReferences () {
      this.saving = true
      try {
        await syncCNReferences({ idempotency_key: globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`, schedule_enabled: true })
        await this.loadReferences()
      } catch (error) {
        this.$message.error(error.backendMessage || this.$t('kcpqData.loadFailed'))
      } finally { this.saving = false }
    },
    async loadReferences () {
      clearTimeout(this.referenceTimer)
      const response = await getCNReferenceStatus()
      this.referenceStatus = response.data
      if (['pending', 'running'].includes(this.referenceStatus.job?.status)) {
        this.referenceTimer = setTimeout(() => this.loadReferences().catch(() => {}), 5000)
      }
    },
    async pollJob (jobId) {
      clearTimeout(this.pollTimer)
      const profile = this.dataProfile
      try {
        const response = await getLocalCNImportJob(jobId, { page: this.jobPage })
        if (profile !== this.dataProfile) return
        this.job = response.data
        if (['queued', 'running'].includes(this.job.status)) {
          this.pollTimer = setTimeout(() => this.pollJob(jobId), 3000)
        } else {
          await this.load()
        }
      } catch (error) {
        this.$message.error(error.backendMessage || this.$t('kcpqData.loadFailed'))
      }
    },
    async startOnline () {
      const payload = { symbols: this.onlineSymbols, start_date: this.startDate, end_date: this.onlineEndDate, timeframe: this.timeframe, incremental: this.incremental, data_profile: this.dataProfile }
      const signature = JSON.stringify(payload)
      if (this.importRequest?.signature !== signature) {
        this.importRequest = { signature, key: globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}` }
      }
      this.saving = true
      try {
        const response = await startLocalCNOnlineImport({ ...payload, idempotency_key: this.importRequest.key })
        this.importRequest = null
        await this.pollJob(response.data.job_id)
      } catch (error) {
        this.$message.error(error.backendMessage || this.$t('kcpqData.loadFailed'))
      } finally {
        this.saving = false
      }
    },
    async retryOnline () {
      this.saving = true
      try {
        await retryLocalCNImportJob(this.job.id, { include_partial: true })
        await this.pollJob(this.job.id)
      } finally {
        this.saving = false
      }
    },
    async load () {
      const profile = this.dataProfile
      this.loading = true
      try {
        const response = await getLocalCNDataStatus({ data_profile: this.dataProfile, page: this.coveragePage })
        if (profile !== this.dataProfile) return
        this.status = response.data || {}
        if (this.dataProfile === 'production') await this.loadReferences()
        if (!this.job) {
          const latest = await getLatestCNImportJob(this.dataProfile)
          if (latest.data) await this.pollJob(latest.data.id)
        }
        if (!this.onlineEndDate) this.onlineEndDate = this.status.latest_completed_session || new Date().toISOString().slice(0, 10)
      } catch (error) {
        this.$message.error(error.backendMessage || this.$t('kcpqData.loadFailed'))
      } finally {
        this.loading = false
      }
    },
    fileChanged (event) {
      this.file = event.target.files && event.target.files[0]
    },
    async initialize () {
      this.saving = true
      try {
        await initializeLocalCNDemo({ days: this.days, end_date: this.endDate })
        this.$message.success(this.$t('kcpqData.initialized'))
        await this.load()
      } finally {
        this.saving = false
      }
    },
    async importCSV () {
      if (!this.file) {
        this.$message.warning(this.$t('kcpqData.selectFile'))
        return
      }
      this.saving = true
      try {
        const response = await importLocalCNCSV(this.file, this.symbol.trim(), this.timeframe, this.dataProfile)
        this.$message.success(this.$t('kcpqData.imported', { count: response.data.rows_written }))
        this.file = null
        await this.load()
      } finally {
        this.saving = false
      }
    }
  }
}
</script>

<style scoped>
.kcpq-data-page { padding: 24px; }
.summary-row { margin: 28px 0; }
.action-row { margin: 16px 0; row-gap: 12px; }
.kcpq-data-page ::v-deep .ant-statistic-content,
.kcpq-data-page ::v-deep .ant-checkbox-wrapper { color: var(--qd-text); }
.kcpq-data-page ::v-deep .ant-statistic-title,
.kcpq-data-page input[type="file"] { color: var(--qd-text-secondary); }
</style>

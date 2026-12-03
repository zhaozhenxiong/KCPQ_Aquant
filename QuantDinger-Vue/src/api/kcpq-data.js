import request from '@/utils/request'

export function getLocalCNDataStatus (params = {}) {
  return request({ url: '/api/kcpq/data/status', method: 'get', params })
}

export function initializeLocalCNDemo (data) {
  return request({ url: '/api/kcpq/data/demo', method: 'post', data })
}

export function importLocalCNCSV (file, symbol, timeframe = '1d', dataProfile = 'acceptance') {
  const data = new FormData()
  data.append('file', file)
  data.append('timeframe', timeframe)
  data.append('data_profile', dataProfile)
  if (symbol) data.append('symbol', symbol)
  return request({ url: '/api/kcpq/data/import', method: 'post', data, timeout: 120000 })
}

export function startLocalCNOnlineImport (data) {
  return request({ url: '/api/kcpq/data/online-import', method: 'post', data })
}

export function getLocalCNImportJob (jobId, params = {}) {
  return request({ url: `/api/kcpq/data/online-import/${jobId}`, method: 'get', params })
}

export function getLatestCNImportJob (dataProfile) {
  return request({ url: '/api/kcpq/data/online-import/latest', method: 'get', params: { data_profile: dataProfile } })
}

export function retryLocalCNImportJob (jobId, data = {}) {
  return request({ url: `/api/kcpq/data/online-import/${jobId}/retry`, method: 'post', data })
}

export function saveCNUpdateSchedule (data) {
  return request({ url: '/api/kcpq/data/update-schedules', method: 'post', data })
}

export function getCNReferenceStatus () {
  return request({ url: '/api/kcpq/data/reference-sync', method: 'get' })
}

export function syncCNReferences (data) {
  return request({ url: '/api/kcpq/data/reference-sync', method: 'post', data })
}

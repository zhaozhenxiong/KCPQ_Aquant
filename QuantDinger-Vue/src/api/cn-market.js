import request from '@/utils/request'

export function getCnMarketOverview () {
  return request({ url: '/api/kcpq/data/market-overview', method: 'get', timeout: 15000 })
}

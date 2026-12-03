import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'
import vm from 'node:vm'

const source = readFileSync(new URL('../../src/views/settings/index.vue', import.meta.url), 'utf8')

function harness (getUniverses, getSystemUniverseOverview = async () => ({ code: 1, data: { universes: [] } })) {
  const script = source.match(/<script>([\s\S]*?)<\/script>/)[1]
    .replace(/^import\s+[\s\S]*?\s+from\s+['"][^'"]+['"]\s*$/gm, '')
    .replace('export default', 'component =')
  const context = { getUniverses, getSystemUniverseOverview, FundamentalSyncPanel: {}, ProviderLogo: {}, baseMixin: {} }
  vm.runInNewContext(script, context)
  const errors = []
  const state = {
    fundamentalUniverseRows: [],
    universeOverview: null,
    selectedUniverseCodes: [],
    universeLoading: false,
    $t: key => key,
    $message: { error: message => errors.push(message) }
  }
  for (const name of ['refreshAccessibleUniverses', 'refreshUniverseOverview']) {
    state[name] = context.component.methods[name].bind(state)
  }
  return { state, errors }
}

test('fundamental selector receives authorized system and private universes', async () => {
  const rows = [{ id: 1, is_system: true, market: 'CNStock' }, { id: 87, is_system: false, market: 'CNStock', member_count: 1 }]
  const { state } = harness(async () => ({ code: 1, data: rows }))
  await state.refreshAccessibleUniverses()
  assert.deepEqual(state.fundamentalUniverseRows, rows)
  assert.match(source, /FundamentalSyncPanel :universes="fundamentalUniverseRows"/)
  assert.match(source, /v-for="item in systemUniverseRows"/)
})

test('system overview refresh loads the scoped selector without changing admin rows', async () => {
  const accessible = [{ id: 1 }, { id: 87 }]
  const overview = { universes: [{ id: 1, code: 'cn300', status: 'active' }], syncable_codes: ['cn300'] }
  const calls = []
  const { state } = harness(async () => {
    calls.push('accessible')
    return { code: 1, data: accessible }
  }, async () => {
    calls.push('system')
    return { code: 1, data: overview }
  })
  await state.refreshUniverseOverview()
  assert.deepEqual(calls.sort(), ['accessible', 'system'])
  assert.equal(state.universeOverview, overview)
  assert.equal(state.universeOverview.universes.length, 1)
  assert.equal(state.fundamentalUniverseRows.length, 2)
  assert.equal(state.selectedUniverseCodes.join(','), 'cn300')
  assert.equal(state.universeLoading, false)
})

test('a scoped listing failure clears stale choices and keeps system administration usable', async () => {
  const { state, errors } = harness(async () => { throw new Error('failed') })
  state.fundamentalUniverseRows = [{ id: 87 }]
  await state.refreshUniverseOverview()
  assert.equal(state.fundamentalUniverseRows.length, 0)
  assert.equal(state.universeOverview.universes.length, 0)
  assert.deepEqual(errors, ['universeManager.loadFailed'])
  assert.equal(state.universeLoading, false)
})

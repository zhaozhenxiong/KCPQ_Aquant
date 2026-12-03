import test from 'node:test'
import assert from 'node:assert/strict'
import { ensureLocalAutoLogin } from '../../src/utils/localAutoLogin.js'

const createStore = () => ({
  isLoggedIn: false,
  token: '',
  userInfo: null,
  setToken (token) {
    this.token = token
    this.isLoggedIn = true
  },
  setUserInfo (info) {
    this.userInfo = info
  }
})

test('local auto-login remains off when the backend does not advertise it', async () => {
  const store = createStore()
  let loginCalls = 0
  const authApi = {
    getSecurityConfig: async () => ({ data: { local_auto_login: false } }),
    localAutoLogin: async () => { loginCalls += 1 }
  }

  assert.equal(await ensureLocalAutoLogin(store, authApi), false)
  assert.equal(store.isLoggedIn, false)
  assert.equal(loginCalls, 0)
})

test('local auto-login stores the issued session and user information', async () => {
  const store = createStore()
  const userinfo = { id: 1, username: 'admin', role: { id: 'admin' } }
  const authApi = {
    getSecurityConfig: async options => {
      assert.equal(options.suppressErrorToast, true)
      return { data: { local_auto_login: true } }
    },
    localAutoLogin: async () => ({ data: { token: 'signed-session', userinfo } })
  }

  assert.equal(await ensureLocalAutoLogin(store, authApi), true)
  assert.equal(store.token, 'signed-session')
  assert.equal(store.userInfo, userinfo)
})

test('local auto-login failure falls back to the normal login route', async () => {
  const store = createStore()
  const authApi = {
    getSecurityConfig: async () => { throw new Error('backend unavailable') },
    localAutoLogin: async () => { throw new Error('must not run') }
  }

  assert.equal(await ensureLocalAutoLogin(store, authApi), false)
  assert.equal(store.isLoggedIn, false)
})

test('existing sessions do not get replaced by local auto-login', async () => {
  const store = createStore()
  store.setToken('existing-session')
  const authApi = {
    getSecurityConfig: async () => { throw new Error('must not run') },
    localAutoLogin: async () => { throw new Error('must not run') }
  }

  assert.equal(await ensureLocalAutoLogin(store, authApi), true)
  assert.equal(store.token, 'existing-session')
})

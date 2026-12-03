import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')

test('desktop route guard attempts local auto-login before redirecting to login', () => {
  const source = read('../../src/permission.js')
  assert.match(source, /router\.beforeEach\(async \(to, from, next\)/)
  assert.match(source, /security\.data\.local_auto_login/)
  assert.match(source, /await store\.dispatch\('LocalAutoLogin'\)/)
  assert.match(source, /suppressErrorNotification: true/)
})

test('desktop local auto-login reuses the normal Vuex session persistence', () => {
  const source = read('../../src/store/modules/user.js')
  const api = read('../../src/api/login.js')
  assert.match(source, /LocalAutoLogin \(\{ dispatch \}\)/)
  assert.match(source, /userInfo\.local_auto_login \? localAutoLogin : login/)
  assert.match(source, /storage\.set\(ACCESS_TOKEN, token, expiresAt\)/)
  assert.match(api, /\/api\/auth\/local-auto-login/)
  assert.match(api, /client_type: 'pc'/)
})

test('desktop proxy forwards the local credential only for loopback hosts', () => {
  const nginx = read('../../deploy/nginx-docker.conf.template')
  assert.match(nginx, /map \$host \$local_auto_login_proxy_token/)
  assert.match(nginx, /default ""/)
  assert.match(nginx, /localhost "\$\{LOCAL_AUTO_LOGIN_PROXY_TOKEN\}"/)
  assert.match(nginx, /127\.0\.0\.1 "\$\{LOCAL_AUTO_LOGIN_PROXY_TOKEN\}"/)
  assert.match(nginx, /X-QuantDinger-Local-Auto-Login \$local_auto_login_proxy_token/)
})

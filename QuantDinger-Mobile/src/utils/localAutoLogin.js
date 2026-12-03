export async function ensureLocalAutoLogin (userStore, authApi) {
  if (userStore.isLoggedIn) return true

  try {
    const config = await authApi.getSecurityConfig({ suppressErrorToast: true })
    if (!config?.data?.local_auto_login) return false

    const response = await authApi.localAutoLogin()
    const token = response?.data?.token
    if (!token) return false

    userStore.setToken(token)
    userStore.setUserInfo(response.data.userinfo || null)
    return true
  } catch (_) {
    return false
  }
}

import { getEnvBaseUrl } from '@/utils'

let registered = ''
let listening = false

function authToken() {
  const value = uni.getStorageSync('token')
  if (!value) return ''
  try {
    return (typeof value === 'string' ? JSON.parse(value) : value).token || ''
  } catch {
    return ''
  }
}

export async function syncMallPush(enabled = true) {
  // #ifdef APP-PLUS
  const token = authToken()
  if (!token || typeof uni.getPushClientId !== 'function') return
  try {
    const { cid } = await uni.getPushClientId()
    const server = getEnvBaseUrl().replace(/\/$/, '')
    const registration = server + '|' + cid + '|' + token
    if (!cid || (enabled && registered === registration)) return
    const res = await uni.request({
      url: server + '/mall/push',
      method: 'POST',
      header: { Authorization: 'Bearer ' + token },
      data: { cid, enabled },
      timeout: 3500
    })
    if ((res.data as { code?: number })?.code === 0) registered = enabled ? registration : ''
  } catch {
    /* The inbox is available offline and the next foreground sync retries. */
  }
  // #endif
}

export function listenMallPush() {
  // #ifdef APP-PLUS
  if (listening || typeof uni.onPushMessage !== 'function') return
  listening = true
  uni.onPushMessage((event) => {
    if (event.type !== 'click' || !authToken()) return
    const data = event.data || {}
    const payload =
      typeof data.payload === 'object' && data.payload ? (data.payload as { module?: string }) : {}
    if (data.title !== '积分商城' && payload.module !== 'mall') return
    uni.setStorageSync('mall-entry', 'messages')
    uni.switchTab({ url: '/pages/mall/index' })
  })
  // #endif
}

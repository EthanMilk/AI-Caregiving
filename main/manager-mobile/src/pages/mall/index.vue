<route lang="jsonc" type="page">
{ "layout": "tabbar", "style": { "navigationBarTitleText": "学习中心" } }
</route>
<script setup lang="ts">
import { ref } from 'vue'
import { onShow } from '@dcloudio/uni-app'
import { syncMallPush } from '@/utils/mallPush'
import { getEnvBaseUrl } from '@/utils'
const src = ref('')
const message = ref('')
let previousToken = '',
  opening = 0,
  issuedAt = 0
function server() {
  return getEnvBaseUrl().replace(/\/$/, '')
}
async function openMall() {
  const attempt = ++opening
  const saved = uni.getStorageSync('token')
  let token = ''
  try {
    token = (typeof saved === 'string' ? JSON.parse(saved) : saved)?.token || ''
  } catch {
    token = ''
  }
  if (!token) {
    src.value = ''
    previousToken = ''
    message.value = '请先登录家长账号'
    return
  }
  const route = String(uni.getStorageSync('mall-entry') || '')
  if (src.value && previousToken === token && !route && Date.now() - issuedAt < 225 * 60 * 1000) return
  src.value = ''
  message.value = '正在打开今日学习…'
  try {
    const result = await uni.request({
      url: server() + '/mall/mobile-ticket',
      method: 'POST',
      header: { Authorization: 'Bearer ' + token },
      data: {}
    })
    const response = result.data as { code: number; data: string; msg: string }
    if (attempt !== opening) return
    if (response.code !== 0) throw Error(response.msg || '商城登录已过期')
    previousToken = token
    issuedAt = Date.now()
    uni.removeStorageSync('mall-entry')
    src.value =
      server() +
      '/mall-ui/index.html#ticket=' +
      encodeURIComponent(response.data) +
      '&view=' +
      encodeURIComponent(route || 'today')
    message.value = ''
    void syncMallPush()
  } catch (e) {
    if (attempt === opening) message.value = e instanceof Error ? e.message : '连接失败，请检查网络'
  }
}
onShow(openMall)
</script>
<template>
  <view
    ><web-view v-if="src" :src="src" /><view v-else class="mall-state"
      ><text>{{ message }}</text
      ><button size="mini" @click="openMall">重新打开</button></view
    ></view
  >
</template>
<style scoped>
.mall-state {
  padding: 70rpx 35rpx;
  background: #fbf7f1;
  color: #182c4b;
  display: flex;
  align-items: center;
  gap: 24rpx;
}
</style>

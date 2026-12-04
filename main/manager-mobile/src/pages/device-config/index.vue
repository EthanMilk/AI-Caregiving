<script setup lang="ts">
import { onLoad } from '@dcloudio/uni-app'
import { onMounted, ref } from 'vue'
import { t } from '@/i18n'
import { toast } from '@/utils/toast'
import UltrasonicConfig from './components/ultrasonic-config.vue'
import WifiConfig from './components/wifi-config.vue'
import WifiSelector from './components/wifi-selector.vue'
import { matchesS31Hotspot, s31HotspotFromScene, s31OtaUrl } from './s31-provisioning.mjs'

// 类型定义
interface WiFiNetwork {
  ssid: string
  rssi: number
  authmode: number
  channel: number
}

// 配网类型
const configType = ref<'wifi' | 'ultrasonic'>('wifi')

// 配网模式选择器状态
const configTypeSelectorShow = ref(false)

const codeScanned = ref(false)
const targetHotspot = ref<ReturnType<typeof s31HotspotFromScene>>(null)
const otaUrl = s31OtaUrl(import.meta.env.VITE_S31_OTA_URL)
const connectingHotspot = ref(false)
const hotspotReady = ref(false)
const wifiSaved = ref(false)

onLoad((options) => {
  if (typeof options?.scene === 'string') {
    codeScanned.value = true
    targetHotspot.value = s31HotspotFromScene(options.scene)
  }
})

async function verifyHotspot(attempts = 1): Promise<void> {
  // #ifdef MP-WEIXIN
  const target = targetHotspot.value
  for (let attempt = 0; target && attempt < attempts; ++attempt) {
    const wifi = await new Promise<{ SSID: string, BSSID?: string } | undefined>((resolve) => {
      wx.getConnectedWifi({
        success: result => resolve(result.wifi),
        fail: () => resolve(undefined),
      })
    })
    if (matchesS31Hotspot(target, wifi))
      return
    if (attempt + 1 < attempts)
      await new Promise(resolve => setTimeout(resolve, 350))
  }
  // #endif
  throw new Error(t('deviceConfig.s31HotspotMismatch'))
}

async function connectHotspot() {
  // #ifdef MP-WEIXIN
  const target = targetHotspot.value
  if (!target || !otaUrl || connectingHotspot.value)
    return
  connectingHotspot.value = true
  wifiSelectorRef.value?.reset()
  hotspotReady.value = false
  try {
    await new Promise<void>((resolve, reject) => {
      wx.startWifi({ success: () => resolve(), fail: reject })
    })
    try {
      await verifyHotspot()
    }
    catch {
      let matched = false
      for (const name of [target.ssid, target.legacySsid]) {
        try {
          await new Promise<void>((resolve, reject) => {
            wx.connectWifi({ SSID: name, BSSID: target.bssid, password: '', success: () => resolve(), fail: reject })
          })
          await verifyHotspot(8)
          matched = true
          break
        } catch {
          // Both generations advertise the same BSSID encoded in the device's QR code.
        }
      }
      if (!matched) throw new Error(t('deviceConfig.s31HotspotMismatch'))
    }
    hotspotReady.value = true
  }
  catch {
    toast.error(t('deviceConfig.s31HotspotMismatch'))
  }
  finally {
    connectingHotspot.value = false
  }
  // #endif
}

function finishWifiSetup() {
  wifiSaved.value = true
  wifiSelectorRef.value?.reset()
}

// WiFi选择器引用
const wifiSelectorRef = ref<InstanceType<typeof WifiSelector>>()

// 选择的WiFi网络信息
const selectedWifiInfo = ref<{
  network: WiFiNetwork | null
  password: string
}>({
  network: null,
  password: '',
})

// 配网模式选项
const configTypeOptions = [
  {
    name: t('deviceConfig.wifiConfig'),
    value: 'wifi' as const,
  },
  // {
  //   name: t('deviceConfig.ultrasonicConfig'),
  //   value: 'ultrasonic' as const,
  // },
]

// 显示配网模式选择器
function showConfigTypeSelector() {
  configTypeSelectorShow.value = true
}

// 配网模式选择器确认
function onConfigTypeConfirm(item: { name: string, value: 'wifi' | 'ultrasonic' }) {
  configType.value = item.value
  configTypeSelectorShow.value = false
}

// 配网模式选择器取消
function onConfigTypeCancel() {
  configTypeSelectorShow.value = false
}

// WiFi网络选择事件
function onNetworkSelected(network: WiFiNetwork | null, password: string) {
  selectedWifiInfo.value = { network, password }
}

// ESP32连接状态变化事件
function onConnectionStatusChange(connected: boolean) {
  console.log('ESP32连接状态:', connected)
}
// 在组件挂载后设置导航栏标题
onMounted(() => {
  uni.setNavigationBarTitle({
    title: t('deviceConfig.pageTitle'),
  })
})
</script>

<template>
  <view class="min-h-screen bg-[#f5f7fb]">
    <wd-navbar :title="t('deviceConfig.pageTitle')" safe-area-inset-top />

    <view class="box-border px-[20rpx]">
      <!-- 配网方式选择 -->
      <view v-if="codeScanned" class="mb-[24rpx] mt-[20rpx] rounded-[12rpx] bg-white p-[24rpx]">
        <text v-if="!targetHotspot">{{ t('deviceConfig.s31InvalidCode') }}</text>
        <text v-else-if="!otaUrl">{{ t('deviceConfig.s31MissingAddress') }}</text>
        <text v-else-if="wifiSaved">{{ t('deviceConfig.s31WifiSaved') }}</text>
        <template v-else>
          <text class="mb-[16rpx] block">
            {{ t('deviceConfig.s31HotspotGuide', { hotspot: targetHotspot.ssid }) }}
          </text>
          <!-- #ifdef MP-WEIXIN -->
          <wd-button :loading="connectingHotspot" @click="connectHotspot">
            {{ t('deviceConfig.s31ConnectHotspot') }}
          </wd-button>
          <!-- #endif -->
        </template>
      </view>
      <view v-if="!codeScanned" class="pb-[20rpx] first:pt-[20rpx]">
        <text class="text-[32rpx] text-[#232338] font-bold">
          {{ t('deviceConfig.configMethod') }}
        </text>
      </view>

      <view v-if="!codeScanned" class="mb-[24rpx] border border-[#eeeeee] rounded-[20rpx] bg-[#fbfbfb] p-[24rpx]" style="box-shadow: 0 2rpx 12rpx rgba(0, 0, 0, 0.04);">
        <view class="flex cursor-pointer items-center justify-between border border-[#eeeeee] rounded-[12rpx] bg-[#f5f7fb] p-[20rpx] transition-all duration-300 active:border-[#336cff] active:bg-[#eef3ff]" @click="showConfigTypeSelector">
          <text class="text-[28rpx] text-[#232338] font-medium">
            {{ t('deviceConfig.configMethod') }}
          </text>
          <text class="mx-[16rpx] flex-1 text-right text-[26rpx] text-[#65686f]">
            {{ configType === 'wifi' ? t('deviceConfig.wifiConfig') : t('deviceConfig.ultrasonicConfig') }}
          </text>
          <wd-icon name="arrow-right" custom-class="text-[20rpx] text-[#9d9ea3]" />
        </view>
      </view>

      <!-- WiFi网络选择 -->
      <view v-if="!codeScanned || (hotspotReady && !wifiSaved)" class="pb-[20rpx]">
        <text class="text-[32rpx] text-[#232338] font-bold">
          {{ t('deviceConfig.networkConfig') }}
        </text>
      </view>

      <view v-if="!codeScanned || (hotspotReady && !wifiSaved)" class="mb-[24rpx] border border-[#eeeeee] rounded-[20rpx] bg-[#fbfbfb] p-[24rpx]" style="box-shadow: 0 2rpx 12rpx rgba(0, 0, 0, 0.04);">
        <wifi-selector
          ref="wifiSelectorRef"
          :verify-hotspot="codeScanned ? verifyHotspot : undefined"
          @network-selected="onNetworkSelected"
          @connection-status="onConnectionStatusChange"
        />
      </view>

      <!-- 配网操作 -->
      <view v-if="selectedWifiInfo.network && (!codeScanned || (hotspotReady && !wifiSaved))" class="flex-1">
        <!-- WiFi配网组件 -->
        <wifi-config
          v-if="configType === 'wifi'"
          :selected-network="selectedWifiInfo.network"
          :password="selectedWifiInfo.password"
          :verify-hotspot="codeScanned ? verifyHotspot : undefined"
          :ota-url="codeScanned ? otaUrl : null"
          @saved="codeScanned && finishWifiSetup()"
        />

        <!-- 超声波配网组件 -->
        <ultrasonic-config
          v-else-if="configType === 'ultrasonic'"
          :selected-network="selectedWifiInfo.network"
          :password="selectedWifiInfo.password"
        />
      </view>
    </view>

    <!-- 配网模式选择器 -->
    <wd-action-sheet
      v-model="configTypeSelectorShow"
      :actions="configTypeOptions.map(item => ({ name: item.name, value: item.value }))"
      @close="onConfigTypeCancel"
      @select="({ item }) => onConfigTypeConfirm(item)"
    />
  </view>
</template>

<route lang="jsonc" type="page">
{
  "style": {
    "navigationBarTitleText": "设备配置",
    "navigationStyle": "custom"
  }
}
</route>

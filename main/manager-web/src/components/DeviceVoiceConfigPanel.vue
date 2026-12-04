<template>
  <section class="voice-config" aria-labelledby="voice-config-title">
    <h2 id="voice-config-title">{{ $t('roleConfig.deviceVoice.title') }}</h2>
    <p v-if="failed" role="status">{{ $t('roleConfig.deviceVoice.unavailable') }}</p>
    <p v-else-if="!config" role="status">{{ $t('roleConfig.deviceVoice.loading') }}</p>
    <p v-else-if="!config.devices.length">{{ $t('roleConfig.deviceVoice.noDevice') }}</p>
    <div v-else class="device-list">
      <article v-for="device in config.devices" :key="device.id" class="device-config">
        <div class="device-heading">
          <strong>{{ device.alias || device.board }}</strong>
          <span>{{ $t('roleConfig.deviceVoice.connection.' + device.presence) }}</span>
          <el-tag v-if="device.status === 'PENDING' && device.playback && device.playback.matchesSaved"
                  size="mini" :type="device.playback.currentSession ? 'success' : 'info'">
            {{ $t(device.playback.currentSession ? 'roleConfig.deviceVoice.voiceApplied'
              : 'roleConfig.deviceVoice.previousVoiceConfirmed') }}
          </el-tag>
          <el-tag v-else size="mini" :type="tagType(device.status)">
            {{ $t('roleConfig.deviceVoice.state.' + device.status) }}
          </el-tag>
        </div>
        <dl v-if="device.loaded" class="loaded-fields">
          <div>
            <dt>{{ $t('roleConfig.deviceVoice.loadedVersion') }}</dt>
            <dd>{{ device.loaded.version }}</dd>
          </div>
          <div v-if="device.loaded.asr">
            <dt>{{ $t('roleConfig.asr') }}</dt><dd>{{ device.loaded.asr }}</dd>
          </div>
          <div v-if="device.loaded.llm">
            <dt>{{ $t('roleConfig.llm') }}</dt><dd>{{ device.loaded.llm }}</dd>
          </div>
          <div v-if="device.loaded.tts">
            <dt>{{ $t('roleConfig.tts') }}</dt><dd>{{ device.loaded.tts }}</dd>
          </div>
          <div v-if="device.loaded.voice">
            <dt>{{ $t('roleConfig.deviceVoice.loadedVoice') }}</dt><dd>{{ device.loaded.voice }}</dd>
          </div>
          <div v-if="device.playback">
            <dt>{{ $t('roleConfig.deviceVoice.playedVoice') }}</dt><dd>{{ device.playback.name }}</dd>
          </div>
        </dl>
        <p v-if="device.loaded" class="loaded-time">
          {{ $t('roleConfig.deviceVoice.loadedAt', {
            time: formatTimestamp(device.loaded.loadedAt)
          }) }}
          <template v-if="device.playback">
            · {{ $t('roleConfig.deviceVoice.playbackConfirmedAt', {
              time: formatTimestamp(device.playback.confirmedAt)
            }) }}
          </template>
        </p>
        <p v-if="device.status === 'PENDING' && device.playback && device.playback.matchesSaved">
          {{ $t('roleConfig.deviceVoice.savedVersionPending', { version: config.savedVersion }) }}
        </p>
      </article>
      <p class="wake-word">{{ $t('roleConfig.deviceVoice.wakeWord') }}</p>
    </div>
  </section>
</template>

<script>
import { formatTimestamp } from '@/utils/deviceTime.mjs';

export default {
  name: 'DeviceVoiceConfigPanel',
  props: {
    config: { type: Object, default: null },
    failed: { type: Boolean, default: false }
  },
  methods: {
    formatTimestamp,
    tagType(status) {
      return { APPLIED: 'success', PENDING: 'warning' }[status] || 'info';
    }
  }
};
</script>

<style scoped>
.voice-config {
  margin: 16px 24px;
  padding: 14px 16px;
  border: 1px solid #dce5f5;
  border-radius: 8px;
  background: #f8faff;
  color: #263650;
}
.voice-config h2 {
  margin: 0 0 8px;
  font-size: 15px;
}
.voice-config p {
  margin: 6px 0 0;
  font-size: 12px;
  color: #485570;
}
.device-list {
  display: grid;
  gap: 10px;
}
.device-config {
  min-width: 0;
  padding: 9px 12px;
  border-radius: 6px;
  background: #fff;
}
.device-heading,
.loaded-fields {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 16px;
  font-size: 13px;
}
.loaded-fields {
  margin: 9px 0 0;
  align-items: flex-start;
}
.loaded-fields > div {
  min-width: 0;
  max-width: 100%;
}
.loaded-fields dt {
  color: #485570;
  font-size: 12px;
}
.loaded-fields dd {
  margin: 2px 0 0;
  overflow-wrap: anywhere;
}
</style>

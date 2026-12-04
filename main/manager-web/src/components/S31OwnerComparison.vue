<template>
  <section v-if="currentThreshold != null || message" class="owner-comparison" aria-label="声纹比对">
    <div class="comparison-heading">
      <div>
        <strong>{{ labels.title }}</strong>
        <span v-if="ownerProfile && !ownerProfile.enabled" class="comparison-threshold">{{ labels.openQuestionMode }}</span>
        <span v-else-if="currentThreshold != null" class="comparison-threshold">{{ labels.threshold }} ≥ {{ Number(currentThreshold).toFixed(2) }}</span>
      </div>
      <el-button type="primary" size="mini" plain native-type="button" :loading="starting"
        :disabled="active || loading || busy || changingProfile || (ownerProfile && !ownerProfile.enabled)" @click="start">{{ labels.start }}</el-button>
    </div>
    <p v-if="active" class="comparison-status" role="status">
      {{ comparison.state === 'CAPTURING' ? labels.speak : labels.wake }}
    </p>
    <div v-else-if="comparison" class="comparison-result" role="status">
      <span>{{ labels.previous }}</span><strong>{{ resultText }}</strong>
      <span>{{ labels.score }} {{ comparison.score == null ? '—' : Number(comparison.score).toFixed(4) }}</span>
      <span v-if="comparison.threshold != null">{{ labels.resultThreshold }} ≥ {{ Number(comparison.threshold).toFixed(2) }}</span>
      <span v-if="formattedTime">{{ formattedTime }}</span>
      <el-button v-if="comparison.playable && !audioUrl" size="mini" type="text" :loading="loadingAudio"
        @click="preview">{{ labels.listen }}</el-button>
    </div>
    <audio v-if="audioUrl" class="comparison-audio" :src="audioUrl" controls preload="metadata"
      :aria-label="labels.listen"></audio>
    <details v-if="currentThreshold != null" @toggle="onToggle">
      <summary>{{ labels.history }}</summary>
      <el-button size="mini" type="text" @click="refresh">{{ labels.refresh }}</el-button>
      <table v-if="recent.length" class="voice-rounds">
        <thead><tr><th v-for="h in labels.columns" :key="h">{{ h }}</th></tr></thead>
        <tbody><tr v-for="row in recent" :key="row.segment">
          <td :title="row.segment">{{ new Date(Number(row.atMs)).toLocaleTimeString() }} · {{ row.segment.slice(0, 8) }}</td>
          <td>{{ describe(row.voiceDecision || row.exitReason) }}
            <details v-if="row.captureVersion" class="segment-metrics"><summary>{{ labels.details }}</summary>
              <div v-for="item in measurements(row)" :key="item">{{ item }}</div>
            </details>
          </td><td>{{ describe(row.wordsDecision) }}</td>
          <td>{{ describe(row.replyKind, '') }} {{ describe(row.delivery || row.exitReason) }}</td>
          <td>{{ row.boardMs == null ? '—' : (Number(row.boardMs) / 1000).toFixed(2) + ' s' }}</td>
        </tr></tbody>
      </table>
      <p v-else>{{ labels.noRounds }}</p>
    </details>
    <p v-if="message" class="comparison-error" role="alert">
      {{ message }}
      <el-button size="mini" type="text" @click="refresh">{{ labels.refresh }}</el-button>
    </p>
  </section>
</template>

<script>
import { getServiceUrl } from '@/apis/api';
import RequestService from '@/apis/httpRequest';

const copy = {
  zh: {
    history: '最近声纹判断', noRounds: '尚无本版录入的判断记录。',
    columns: ['时间 / 语音片段', '说话人判断', '语音输入', '回答', '实际答案首帧'],
    details: '本段依据', units: ['接受门槛','整句相似度','有效人声','送比时长','麦克风 RMS','峰值','削顶采样数','最先未通过的片段起点','片段相似度','与背景说话人的分差','口令确认','云端转写','转写次数','确认语首帧','输入校验等待','首段输出校验'],
    states: { MATCH:'直接匹配', MATCH_CODE:'本题口令通过', HISTORIC_MATCH:'匹配（旧记录）', SPEAKER:'说话人不匹配', SPEAKER_CHANGE:'分段身份未通过', PLAYBACK_OR_UNCERTAIN:'回放或不确定',
      OUTSIDE_WINDOW:'会话窗口已关闭', SUPERSEDED:'已被新一轮替代', QUEUE_FULL:'队列已满', QUEUE_EXPIRED:'排队超时', INVALID_CAPTURE:'采集不完整', UNROUTED:'未进入回答', ROUTE_ERROR:'处理异常', PRIOR_OUTPUT:'上一轮仍在播报', CLOUD_TIMEOUT:'云端转写超时', CLOUD_UNAVAILABLE:'云端转写不可用', ARITHMETIC:'本地算术', OWNER_UNAVAILABLE:'主人模板不可用',
      NO_MATCH:'未匹配', NO_SPEECH:'有效人声不足', NON_SPEECH:'非语音', ACCEPT:'已接收', REPEAT:'请重说', IGNORE:'已忽略',
      MODEL:'模型回答', FIXED:'固定说明', FALLBACK:'兜底', SENT:'已下发', INTERRUPTED:'被打断', FAILED:'失败',
      PROVIDER_TIMEOUT:'声纹服务超时', PROVIDER_ERROR:'声纹服务异常', ACCESS_DENIED:'声纹服务拒绝', INVALID_SAMPLE:'无效片段' },
    title: '声纹比对', threshold: '当前直接匹配门槛', previous: '上次手动比对', resultThreshold: '当时门槛', start: '比对一次', listen: '试听本次录音', score: '相似度',
    openQuestionMode: '问答声纹校验已关闭 · 可直接提问',
    wake: '请唤醒「小影」，等问候播完，再连续说一句话。',
    speak: '设备已唤醒，请连续说一句话。',
    match: '匹配成功', noMatch: '未匹配', noSpeech: '人声不足', expired: '本次已超时',
    failed: '比对未完成', error: '暂时无法读取比对记录', refresh: '刷新状态'
  },
  en: {
    history: 'Recent voice checks', noRounds: 'No checks recorded for this release.',
    columns: ['Time / utterance', 'Speaker', 'Speech input', 'Reply', 'First audio write'],
    details: 'Segment evidence', units: ['Threshold','Utterance similarity','Voiced audio','Compared audio','Microphone RMS','Peak','Clipped samples','First rejected window start','Window similarity','Window cohort margin','Code confirmation','Cloud ASR','ASR attempts','Cue first write','Input review wait','First output review'],
    states: { MATCH:'Direct match', MATCH_CODE:'Code confirmed', HISTORIC_MATCH:'Matched (older record)', SPEAKER:'Other speaker', SPEAKER_CHANGE:'Segment identity check failed', PLAYBACK_OR_UNCERTAIN:'Playback or uncertain',
      OUTSIDE_WINDOW:'Closed conversation', SUPERSEDED:'Superseded', QUEUE_FULL:'Queue full', QUEUE_EXPIRED:'Queue expired', INVALID_CAPTURE:'Invalid capture', UNROUTED:'Unrouted', ROUTE_ERROR:'Processing error', PRIOR_OUTPUT:'Previous playback active', CLOUD_TIMEOUT:'ASR timeout', CLOUD_UNAVAILABLE:'ASR unavailable', ARITHMETIC:'Local arithmetic', OWNER_UNAVAILABLE:'Owner unavailable',
      NO_SPEECH:'Insufficient speech', NON_SPEECH:'Non-speech', ACCEPT:'Accepted', REPEAT:'Repeat', IGNORE:'Ignored',
      MODEL:'Model', FIXED:'Fixed', SENT:'Sent', INTERRUPTED:'Interrupted', FAILED:'Failed' },
    title: 'Voiceprint check', threshold: 'Current direct-match threshold', previous: 'Last manual check', resultThreshold: 'Threshold at the time', start: 'Compare once', listen: 'Listen to this recording', score: 'Similarity',
    openQuestionMode: 'Voiceprint checks are off for conversations',
    wake: 'Wake the S31, wait for its greeting to finish, then say one complete sentence.',
    speak: 'The S31 is awake. Say one complete sentence.',
    match: 'Matched', noMatch: 'No match', noSpeech: 'Insufficient speech', expired: 'This request expired',
    failed: 'Comparison did not finish', error: 'The comparison record is unavailable', refresh: 'Refresh status'
  }
};

function request(path, error, method = 'GET', body = undefined, type = 'json') {
  return new Promise((resolve, reject) => {
    const call = RequestService.sendRequest().url(getServiceUrl() + path).method(method).type(type);
    if (body) call.data(body);
    call.success(({ data }) => {
      if (type === 'blob' && data instanceof Blob && data.type.startsWith('audio/')) {
        resolve(data);
      } else if (type === 'json' && data && data.code === 0) {
        resolve(data.data);
      } else {
        reject(new Error((data && data.msg) || error));
      }
    }).fail(res => reject(new Error(res?.data?.msg || error)))
      .networkFail(() => reject(new Error(error))).send();
  });
}

function comparisonId() {
  const bytes = window.crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join('');
}

export default {
  name: 'S31OwnerComparison',
  props: { agentId: { type: String, required: true } },
  data: () => ({
    recent: [], comparison: null, currentThreshold: null, ownerProfile: null, profileEpoch: 0, changingProfile: false, requestId: '', timer: null, disposed: false, loading: true, busy: false,
    starting: false, loadingAudio: false, selectedCheck: '', message: '', audioUrl: ''
  }),
  computed: {
    labels() {
      return String(this.$i18n.locale).startsWith('zh') ? copy.zh : copy.en;
    },
    path() {
      return '/agent/voice-print/' + encodeURIComponent(this.agentId) + '/comparison';
    },
    active() {
      return this.comparison && ['WAITING', 'CAPTURING'].includes(this.comparison.state);
    },
    resultText() {
      const state = this.comparison && this.comparison.state;
      if (state === 'MATCH') return this.labels.match;
      if (this.labels.states[state]) return this.labels.states[state];
      return { MATCH: this.labels.match, NO_MATCH: this.labels.noMatch, NO_SPEECH: this.labels.noSpeech,
        EXPIRED: this.labels.expired }[state] || this.labels.failed;
    },
    formattedTime() {
      const value = this.comparison?.completedAt;
      if (!value) return '';
      const timestamp = new Date(value);
      return Number.isNaN(timestamp.getTime()) ? '' : timestamp.toLocaleString();
    }
  },
  mounted() {
    this.refresh();
  },
  beforeDestroy() {
    this.disposed = true;
    clearTimeout(this.timer);
    this.clearAudio();
  },
  methods: {
    applyProfile(profile) {
      this.ownerProfile = profile || null;
      this.$emit('owner-profile', this.ownerProfile);
    },
    async setProfileEnabled(previous, enabled) {
      const epoch = ++this.profileEpoch;
      this.changingProfile = true;
      try {
        const state = await request(this.path + '/profiles/' + encodeURIComponent(previous.speakerId) + '/availability',
          this.labels.error, 'PUT', { enabled, version: previous.version });
        if (this.disposed || this.profileEpoch !== epoch) return;
        this.applyProfile(state);
        if (!state.enabled) this.selectedCheck = this.requestId = '';
      } finally {
        this.changingProfile = false;
      }
      await this.refresh();
    },
    measurements(row) {
      return ['thresholdMilli','scoreMilli','voicedMs','comparedMs','rms','peak','clipped','windowStartMs','windowScoreMilli','windowMarginMilli',
        'challengeMs','cloudMs','attempts','cueMs','inputReviewMs','outputReviewMs'].flatMap((key, index) => {
        if (row[key] == null) return [];
        const n = Number(row[key]);
        const value = key.endsWith('Milli') ? (n / 1000).toFixed(3) : key.endsWith('Ms') ? (n / 1000).toFixed(2) + ' s' : n;
        return [this.labels.units[index] + ' ' + value];
      });
    },
    describe(value, empty = '—') {
      if (value === 'VOICEPRINT_SKIPPED') return this.labels === copy.zh ? '免声纹问答' : 'Voiceprint skipped';
      if (value === 'PROFILE_DISABLED') return this.labels === copy.zh ? '主人声纹已停用' : 'Owner voiceprint disabled';
      return value ? this.labels.states[value] || value : empty;
    },
    onToggle(event) { if (event.target.open) this.refresh(); },
    clearAudio() {
      if (this.audioUrl) URL.revokeObjectURL(this.audioUrl);
      this.audioUrl = '';
    },
    accept(result) {
      if (this.disposed) return;
      if (this.comparison?.requestId !== result?.requestId) this.clearAudio();
      this.comparison = result;
      if (result) this.selectedCheck = result.requestId;
      if (result && !this.active) this.requestId = '';
    },
    schedule() {
      clearTimeout(this.timer);
      if (!this.disposed && this.active) this.timer = setTimeout(() => this.refresh(), 2000);
    },
    async refresh() {
      if (this.disposed || this.busy || this.starting || this.changingProfile) return;
      this.busy = true;
      const epoch = this.profileEpoch;
      clearTimeout(this.timer);
      try {
        const query = '?includeCurrentThreshold=true' + (this.selectedCheck ? '&requestId=' + encodeURIComponent(this.selectedCheck) : '');
        const status = await request(this.path + query, this.labels.error);
        if (this.disposed || epoch !== this.profileEpoch) return;
        this.applyProfile(status.ownerProfile);
        this.currentThreshold = status.currentThreshold;
        this.recent = status.recent || [];
        this.accept(status.comparison);
        this.message = '';
        this.schedule();
      } catch (error) {
        if (!this.disposed) this.message = error.message;
      } finally {
        if (!this.disposed) {
          this.busy = false;
          this.loading = false;
        }
      }
    },
    async start() {
      if (this.starting || this.active || this.busy || this.changingProfile || this.ownerProfile?.enabled === false) return;
      this.starting = true;
      this.message = '';
      if (!this.requestId) this.requestId = comparisonId();
      try {
        this.accept(await request(this.path, this.labels.error, 'POST', { requestId: this.requestId }));
        this.schedule();
      } catch (error) {
        if (!this.disposed) this.message = error.message;
      } finally {
        if (!this.disposed) this.starting = false;
      }
    },
    async preview() {
      if (this.loadingAudio || !this.comparison?.playable) return;
      this.loadingAudio = true;
      const id = this.comparison.requestId;
      try {
        const blob = await request(this.path + '/' + encodeURIComponent(id) + '/audio',
          this.labels.error, 'GET', undefined, 'blob');
        if (!this.disposed && this.comparison?.requestId === id) {
          this.clearAudio();
          this.audioUrl = URL.createObjectURL(blob);
        }
      } catch (error) {
        if (!this.disposed) this.message = error.message;
      } finally {
        if (!this.disposed) this.loadingAudio = false;
      }
    }
  }
};
</script>

<style scoped>
.voice-rounds { width: 100%; border-collapse: collapse; font-size: 13px; }
.voice-rounds th, .voice-rounds td { padding: 6px 8px; text-align: left; border-bottom: 1px solid #e4e7ed; }
details { margin-top: 12px; } summary { cursor: pointer; }
.owner-comparison {
  margin: 0 0 18px;
  padding: 12px 14px;
  border: 1px solid #dae4fa;
  border-radius: 10px;
  background-color: #f6f8ff;
}
.comparison-heading, .comparison-result {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
}
.comparison-heading { justify-content: space-between; }
.comparison-threshold { margin-left: 10px; font-size: 12px; color: #536686; }
.comparison-status, .comparison-result, .comparison-error { margin: 8px 0 0; font-size: 13px; }
.comparison-error { color: #a52832; }
.comparison-audio { width: 100%; margin-top: 8px; }
</style>

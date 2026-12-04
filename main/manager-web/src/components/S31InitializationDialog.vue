<template>
  <el-dialog :title="t('S31 初始化', 'Set up S31')" :visible="visible" width="min(460px, 92vw)"
    @update:visible="$emit('update:visible', $event)">
    <el-form v-if="editing && available" label-position="top" @submit.native.prevent="save">
      <el-form-item :label="t('宠物名称', 'Pet name')">
        <el-input v-model="name" :disabled="busy" :maxlength="status.wakeStatus ? 6 : 16" show-word-limit />
        <small v-if="status.wakeStatus">{{ t('用 2 到 6 个汉字，名称也是设备的唤醒词。',
          'Use 2 to 6 Chinese characters. The name is also the wake word.') }}</small>
      </el-form-item>
    </el-form>
    <p v-if="!editing && status.name"><strong>{{ t('宠物名称', 'Pet name') }}</strong> {{ status.name }}</p>
    <p role="status" aria-live="polite">{{ detail }}</p>
    <p v-if="error" role="alert" class="initialization-error">{{ error }}</p>
    <template slot="footer">
      <el-button size="small" :disabled="busy" @click="load">{{ t('刷新状态', 'Refresh') }}</el-button>
      <el-button v-if="editing && available" size="small" type="primary" :loading="busy"
        :disabled="!name.trim()" @click="save">{{ t('保存名称', 'Save name') }}</el-button>
      <el-button v-else-if="canVerify" size="small" type="primary" :loading="busy" @click="verify">
        {{ status.state === 'retry' ? t('重新读词', 'Read again') : t('开始主人声纹验证', 'Verify owner voice') }}
      </el-button>
      <el-button v-else-if="status.state === 'complete'" size="small" @click="edit">
        {{ t('重新开始', 'Start again') }}
      </el-button>
      <el-button v-else-if="status.wakeStatus === 'rejected'" size="small" @click="edit">
        {{ t('修改名称', 'Change name') }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script>
import { initialization } from '@/apis/module/s31Initialization';

const PENDING = ['armed', 'claimed', 'reading', 'comparing'];

export default {
  props: {
    visible: { type: Boolean, default: false },
    deviceId: { type: String, default: '' }
  },
  data() {
    return { status: {}, name: '', editing: false, busy: false, error: '', epoch: 0, timer: null };
  },
  computed: {
    available() {
      return Boolean(this.status.state) && this.status.state !== 'unavailable';
    },
    canVerify() {
      return (!this.status.wakeStatus || this.status.wakeStatus === 'applied') &&
        ['named', 'retry', 'owner_unavailable', 'service_unavailable'].includes(this.status.state);
    },
    detail() {
      if (this.status.wakeStatus === 'pending') {
        return this.t('名称已保存。请让 S31 保持联网待机，等屏幕和唤醒词更新。',
          'Name saved. Keep S31 online and idle while its display and wake word update.');
      }
      if (this.status.wakeStatus === 'rejected') {
        return this.t('设备未能应用新唤醒词。旧词仍可用，请修改名称后再试。',
          'S31 could not apply the new wake word. Change the name and try again.');
      }
      const messages = {
        name_required: ['保存名称后，验证已登记的主人声纹。', 'Save the name, then verify the enrolled owner voice.'],
        named: ['名称已保存，可以开始主人声纹验证。', 'Name saved. You can verify the owner voice.'],
        armed: ['保持安静，等 S31 显示「验证主人声纹」。设备若在待机，可先唤醒一次。',
          'Wait for the owner verification prompt on S31. Wake it once if it is idle.'],
        claimed: ['S31 正在准备屏幕提示。', 'S31 is preparing the on-screen prompt.'],
        reading: ['请本人按 S31 屏幕上的句子读一遍。', 'Read the sentence shown on the S31 screen.'],
        comparing: ['正在使用已登记的声纹比对。', 'Checking against the enrolled voiceprint.'],
        retry: ['本次验证未完成。名称已保存，可以重新读词。', 'Verification did not finish. The name is saved. You can read again.'],
        complete: ['主人声纹已确认。等设备提示退出后，就可以开始聊天。',
          'Owner voice confirmed. Once the device prompt closes, start chatting.'],
        owner_unavailable: ['当前智能体没有可验证的主人声纹。', 'An enrolled owner voice is unavailable for this agent.'],
        service_unavailable: ['本机声纹服务暂不可用，恢复后可以重试。', 'The local voiceprint service is unavailable. Retry when it returns.'],
        unavailable: ['当前账号或设备无法使用此初始化入口。', 'Setup is unavailable for this account or device.']
      };
      const retryMessages = {
        read_not_heard: ['没听到完整短句，请重新读一遍。', 'The full sentence was not captured. Read it again.'],
        read_prompt_unmatched: ['没听清屏幕上的短句，请重新读一遍。', 'The on-screen sentence did not match. Read it again.'],
        read_interrupted: ['读词被打断，请在设备就绪后重试。', 'Reading was interrupted. Retry when the device is ready.'],
        read_service_unavailable: ['语音识别暂未完成，请重新读一遍。', 'Speech recognition did not finish. Read again.'],
        display_unavailable: ['设备未能显示读词提示，请重试。', 'The device did not show the reading prompt. Retry.'],
        voice_not_matched: ['声纹未匹配已登记的主人，请重新读词。', 'The enrolled owner voice did not match. Read again.'],
        voice_unavailable: ['声纹比对暂未完成，请重试。', 'Voiceprint comparison did not finish. Retry.'],
        expired: ['本次验证超时，请重新读词。', 'Verification timed out. Read again.']
      };
      const text = this.status.state === 'retry'
        ? retryMessages[this.status.retryReason] || messages.retry
        : messages[this.status.state];
      return text ? this.t(...text) : '';
    }
  },
  watch: {
    visible() { this.openDevice(); },
    deviceId() { if (this.visible) this.openDevice(); }
  },
  mounted() { if (this.visible) this.openDevice(); },
  beforeDestroy() { this.invalidate(); },
  methods: {
    t(zh, en) { return this.$i18n.locale.toLowerCase().startsWith('zh') ? zh : en; },
    invalidate() {
      this.epoch++;
      clearTimeout(this.timer);
      this.timer = null;
    },
    openDevice() {
      this.invalidate();
      this.status = {};
      this.name = '';
      this.editing = false;
      this.busy = false;
      this.error = '';
      if (this.visible) this.load();
    },
    edit() {
      this.name = this.status.name || '';
      this.editing = true;
    },
    load() { this.perform(); },
    save() { if (this.name.trim()) this.perform('name'); },
    verify() { this.perform('verify'); },
    async perform(action) {
      if (!this.visible || !this.deviceId || this.busy) return;
      clearTimeout(this.timer);
      const epoch = this.epoch;
      const id = this.deviceId;
      this.busy = true;
      this.error = '';
      try {
        const status = await initialization(id, action, this.name);
        if (epoch !== this.epoch || id !== this.deviceId || !this.visible) return;
        this.status = status;
        if (action === 'name' && status.state === 'named') this.editing = false;
        if ((status.state === 'name_required' || status.wakeStatus === 'required') && !this.editing) this.edit();
      } catch (error) {
        if (epoch === this.epoch) this.error = this.t('操作暂未完成，请刷新后重试。', 'Try refreshing and repeating the action.');
      } finally {
        if (epoch === this.epoch) {
          this.busy = false;
          if (PENDING.includes(this.status.state) || this.status.wakeStatus === 'pending') {
            this.timer = setTimeout(this.load, 1700);
          }
        }
      }
    }
  }
};
</script>

<style scoped>
.initialization-error { color: #b42318; }
</style>

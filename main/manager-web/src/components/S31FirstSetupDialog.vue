<template>
  <el-dialog :title="label('首次设置', 'First setup')" :visible="visible" width="min(460px, 92vw)"
    @update:visible="$emit('update:visible', $event)">
    <div v-loading="busy">
      <p v-if="status.name"><strong>{{ label('设备名称', 'Device name') }}</strong> {{ status.name }}</p>
      <p role="status">{{ detail }}</p>
    </div>
    <template slot="footer">
      <el-button size="small" :disabled="busy" @click="load">{{ label('刷新状态', 'Refresh') }}</el-button>
      <el-button v-if="canApprove" size="small" type="primary" :loading="busy" @click="approve">
        {{ label('确认并允许登记', 'Confirm and allow enrollment') }}
      </el-button>
    </template>
  </el-dialog>
</template>

<script>
import Api from '@/apis/api';

export default {
  props: {
    visible: { type: Boolean, default: false },
    deviceId: { type: String, default: '' }
  },
  data() {
    return { status: {}, busy: false, request: 0 };
  },
  computed: {
    canApprove() {
      return ['awaiting_owner', 'needs_approval', 'provider_unavailable'].includes(this.status.state);
    },
    detail() {
      const messages = {
        unavailable: ['请在 S31 本地配网页输入六位码发起首次设置，随后让设备联网。',
          'Start setup with the six-digit code on the S31’s local portal, then connect it to Wi-Fi.'],
        awaiting_owner: ['确认设备名称后，请主人在安静处按设备屏幕提示读一小段。用于登记的语音不进入聊天记录。',
          'Confirm the name, then have the owner read the short prompt on the S31 in a quiet place. The enrollment sample is not added to chat history.'],
        ready: ['可以登记了。请在五分钟内唤醒待机的 S31，按设备屏幕上的提示朗读。',
          'Wake the idle S31 within five minutes and read the prompt shown on its screen.'],
        recording: ['S31 正在等待或处理本次录音。', 'The S31 is waiting for or processing this recording.'],
        registered: ['主人声纹已登记。', 'The owner’s voiceprint has been enrolled.'],
        needs_approval: ['设备名称已经同步。再次确认可重新登记。', 'The name is synced. Confirm to make a new enrollment attempt.'],
        provider_unavailable: ['设备名称已经同步。声纹服务尚不可用，恢复后可再登记。',
          'The name is synced. Voice enrollment can continue when its service is available.'],
        error: ['暂时无法读取或保存，请刷新重试。', 'Could not read or save setup. Refresh to try again.']
      };
      const message = messages[this.status.state];
      return message ? this.label(...message) : '';
    }
  },
  watch: {
    visible(value) {
      if (value) {
        this.status = {};
        this.load();
      } else {
        this.request += 1;
        this.busy = false;
      }
    }
  },
  methods: {
    label(chinese, english) {
      return this.$i18n.locale.replace('_', '-').startsWith('zh') ? chinese : english;
    },
    load() {
      this.perform(Api.device.getFirstSetup);
    },
    approve() {
      this.perform(Api.device.approveFirstSetup, true);
    },
    perform(action, approved = false) {
      if (!this.deviceId || this.busy) return;
      const id = this.deviceId;
      const current = ++this.request;
      this.busy = true;
      const done = status => {
        if (current !== this.request || this.deviceId !== id) return;
        this.busy = false;
        this.status = status;
        if (approved && ['ready', 'provider_unavailable'].includes(status.state)) {
          this.$emit('synced', { id, name: status.name });
        }
      };
      action(id, ({ data }) => done(data && data.code === 0 ? data.data : { state: 'error' }),
        () => done({ state: 'error' }));
    }
  }
};
</script>

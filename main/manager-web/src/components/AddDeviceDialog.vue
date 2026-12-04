<template>
  <CustomDialog
    :title="replacement ? '换机迁移' : $t('device.dialogTitle')"
    :visible.sync="visible"
    width="420px"
    :confirmLoading="loading || contextLoading"
    @confirm="confirm"
    @cancel="cancel"
    @close="handleClose"
    :confirmText="completed ? '完成' : pendingMac ? '刷新状态' : replacement ? '确认换机' : $t('device.confirmButton')"
    :cancelText="pendingMac ? '关闭' : $t('device.cancelButton')"
  >
    <div class="add-device-body">
      <div class="add-device-label">
        <span class="required">*</span>
        {{ $t('device.verificationCode') }}
      </div>
      <el-input
        :placeholder="$t('device.verificationCodePlaceholder')"
        v-model="deviceCode"
        :disabled="!!pendingMac"
        class="add-device-input"
        @keyup.enter.native="confirm"
      />
      <p class="onboarding-help">在设备屏幕查看六位码。已绑定设备通常无需重新绑定；设备提示恢复连接时，请在原智能体中操作。</p>
      <div v-if="primaryContext && primaryContext.childLinked" class="onboarding-help">
        <p>该孩子使用专属智能体，同一时间只使用一台主设备。</p>
        <template v-if="replacement">
          <p>{{ completed ? '新主设备：' : '原主设备：' }}{{ completed ? pendingMac : primaryContext.primaryMac || '暂无' }}</p>
          <p>请输入新设备的六位码。宠物名字、性格、记忆和学习记录会保留；新设备验证成功后，旧设备才停用。</p>
          <el-checkbox v-if="!pendingMac" v-model="replaceConfirmed">我确认更换这名孩子的主设备</el-checkbox>
        </template>
        <p v-else-if="primaryContext.primaryMac">已有主设备。恢复原设备可填写验证码；更换硬件请关闭本窗口，使用“换机迁移”。</p>
        <p v-if="primaryContext.pending && !pendingMac">有设备正在等待验证。
          <el-button type="text" :disabled="loading || contextLoading" @click="cancelTransfer">取消待验证换机</el-button>
        </p>
        <el-button v-if="!pendingMac" type="text" :disabled="loading || contextLoading" @click="loadContext">刷新主设备信息</el-button>
      </div>
      <p v-if="stage" class="onboarding-stage" role="status" aria-live="polite">{{ stage }}</p>
    </div>
  </CustomDialog>
</template>

<script>
import Api from '@/apis/api';
import CustomDialog from './CustomDialog.vue';
import { contextStorageKey } from '@/utils/associationContext.mjs';

export default {
  name: 'AddDeviceDialog',
  components: { CustomDialog },
  props: {
    visible: { type: Boolean, required: true },
    agentId: { type: String, required: true },
    replacement: { type: Boolean, default: false }
  },
  data() {
    return {
      deviceCode: "",
      primaryContext: null, contextLoading: false, replaceConfirmed: false,
      loading: false,
      pendingMac: '', stage: '', pollTimer: null, pollCount: 0, requestEpoch: 0, completed: false, identityRefreshDone: false,
    }
  },
  watch: {
    visible(value) { if (!value) this.reset(); else this.loadContext(); },
    agentId() { this.reset(); if(this.visible)this.loadContext(); }
  },
  mounted() { if(this.visible)this.loadContext(); },
  beforeDestroy() { this.reset(); },
  methods: {
    loadContext() {
      if(!this.visible || this.loading || this.pendingMac)return;
      const epoch=++this.requestEpoch,agent=this.agentId,actor=contextStorageKey(this.$store.state.userInfo);
      this.contextLoading=true;this.primaryContext=null;this.replaceConfirmed=false;
      Api.device.getPrimaryContext(agent,({data})=>{
        if(!this.isCurrent(epoch,agent,actor))return;
        this.contextLoading=false;
        if(data.code!==0){this.stage=data.msg||'主设备信息读取失败，请刷新重试。';return;}
        this.primaryContext=data.data;this.stage='';
      },()=>{if(this.isCurrent(epoch,agent,actor)){this.contextLoading=false;this.stage='主设备信息暂不可达，请刷新重试。';}});
    },
    cancelTransfer() {
      if(this.loading||this.contextLoading||!this.primaryContext?.pending)return;
      const epoch=++this.requestEpoch,agent=this.agentId,actor=contextStorageKey(this.$store.state.userInfo);
      this.contextLoading=true;
      Api.device.cancelReplacement(agent,{transferId:this.primaryContext.pending.id,expectedGeneration:this.primaryContext.generation},({data})=>{
        if(!this.isCurrent(epoch,agent,actor))return;
        this.contextLoading=false;
        if(data.code!==0){this.stage=data.msg||'取消结果未确认，请刷新主设备信息。';return;}
        this.loadContext();this.$emit('refresh');
      },()=>{if(this.isCurrent(epoch,agent,actor)){this.contextLoading=false;this.stage='取消结果未确认，请刷新主设备信息。';}});
    },
    confirm() {
      if (this.loading || this.contextLoading) return;
      if (this.completed) { this.closeDialog(); return; }
      if (this.pendingMac) { this.pollCount = 0; this.checkStatus(); return; }
      if(!this.primaryContext){this.loadContext();return;}
      if(this.replacement && (!this.primaryContext.childLinked || !this.primaryContext.primaryMac || !this.replaceConfirmed)) {
        this.$message.error('请确认原主设备和换机选项；没有主设备时请使用普通绑定。');return;
      }
      this.deviceCode = this.deviceCode.trim();
      if (!/^\d{6}$/.test(this.deviceCode)) {
        this.$message.error(this.$t('device.input6DigitCode'));
        return;
      }
      this.loading = true;
      const epoch = ++this.requestEpoch, agent = this.agentId;
      const actor = contextStorageKey(this.$store.state.userInfo);
      const success=({ data }) => {
          if (!this.isCurrent(epoch, agent, actor)) return;
          this.loading = false;
          if (data.code === 0) {
            this.$emit('refresh');
            if (data.data && data.data.mac) {
              this.pendingMac = data.data.mac;
              this.stage = '账号关联已建立，等待设备保存身份信息并验证。';
              this.checkStatus();
              return;
            }
            if(this.replacement || this.primaryContext?.childLinked) {
              this.stage='绑定结果尚未取得设备验证回执，请刷新主设备信息后在设备管理中核对。';return;
            }
            this.$message.success({
              message: this.$t('device.bindSuccess'),
              showClose: true
            });
            this.closeDialog();
          } else {
            this.$message.error({
              message: data.msg || this.$t('device.bindFailed'),
              showClose: true
            });
          }
        };
      const failure=(err) => {
          if (!this.isCurrent(epoch, agent, actor)) return;
          this.loading = false;
          const msg = err && err.data && err.data.msg;
          this.$message.error({
            message: msg || this.$t('device.bindFailed'),
            showClose: true
          });
        };
      if(this.replacement)Api.device.replaceDevice(this.agentId,this.deviceCode,{
        expectedPrimaryMac:this.primaryContext.primaryMac,expectedGeneration:this.primaryContext.generation,confirmed:this.replaceConfirmed
      },success,failure);
      else Api.device.bindDevice(this.agentId,this.deviceCode,success,failure);
    },
    isCurrent(epoch, agent, actor) {
      return this.visible && epoch === this.requestEpoch && agent === this.agentId &&
        actor === contextStorageKey(this.$store.state.userInfo);
    },
    checkStatus() {
      clearTimeout(this.pollTimer);
      if (!this.visible || !this.pendingMac) return;
      const epoch = ++this.requestEpoch, agent = this.agentId;
      const actor = contextStorageKey(this.$store.state.userInfo);
      const retry = message => {
        if (!this.isCurrent(epoch, agent, actor)) return;
        this.stage = message;
        if (++this.pollCount < 30) this.pollTimer = setTimeout(() => this.checkStatus(), 2000);
        else this.stage += ' 可点击“刷新状态”重新查看，或在设备管理中继续检查。';
      };
      Api.device.getOnboardingStatus(this.pendingMac, ({ data }) => {
        if (!this.isCurrent(epoch, agent, actor)) return;
        if (data.code !== 0) { retry(data.msg || '暂时无法读取设备状态。'); return; }
        if (data.data && data.data.voiceConnected && data.data.authenticated) {
          this.completed = true;
          this.stage = this.replacement ? '换机身份验证与语音连接已完成，宠物和学习档案已保留。' : '设备身份验证与语音连接已完成，可以使用。';
          this.$emit('refresh');
          this.$message.success('设备绑定与身份验证已完成');
        } else if (data.data && data.data.authenticated) {
          if (!this.identityRefreshDone) { this.identityRefreshDone = true; this.$emit('refresh'); }
          retry('设备身份验证已完成，正在确认语音连接。请保持设备联网。');
        }
        else retry('账号关联已建立，等待设备完成身份验证。请保持设备联网。');
      }, () => retry('服务端暂不可达，当前设备完成状态尚未确认。'));
    },
    reset() {
      this.requestEpoch++;
      clearTimeout(this.pollTimer);
      this.pendingMac = ''; this.stage = ''; this.pollCount = 0;
      this.completed = false;
      this.identityRefreshDone = false;
      this.primaryContext=null;this.contextLoading=false;this.replaceConfirmed=false;
      this.loading = false; this.deviceCode = '';
    },
    closeDialog() {
      this.reset();
      this.$emit('update:visible', false);
    },
    cancel() {
      this.closeDialog();
    },
    handleClose() {
      this.closeDialog();
    }
  }
}
</script>

<style scoped>
.onboarding-help { font-size: 12px; line-height: 1.6; color: #64748b; margin: 12px 0; }
.onboarding-stage { padding: 12px; border-radius: 6px; background: #edf4ff; line-height: 1.7; color: #254879; }
.add-device-body {
  padding: 6px 4px 4px;
}

.add-device-label {
  font-size: 14px;
  color: #475569;
  text-align: left;
  margin-bottom: 12px;
}

.add-device-label .required {
  color: #f56c6c;
  margin-right: 2px;
}

.add-device-input ::v-deep(.el-input__inner) {
  height: 40px;
  border-radius: 8px;
  border-color: #e2e8f0;
  font-size: 14px;
}
</style>

<template>
  <el-dialog title="设备首次设置" :visible="visible" width="min(520px, 94vw)" :close-on-click-modal="false"
    :show-close="!submitting" :close-on-press-escape="!submitting" @update:visible="$emit('update:visible', $event)">
    <div class="child-device-setup" v-loading="loading" :aria-busy="loading || submitting">
      <p v-if="state.device"><strong>当前设备</strong> {{ state.device.alias || state.device.board }}</p>
      <p v-if="error" role="alert" class="setup-error">{{ error }}</p>
      <div v-if="state.state === 'assigned'" role="status" class="setup-note">
        <p><strong>已关联孩子</strong> {{ state.device.childName }}</p>
        <p>为这个孩子更换硬件时，请在设备管理使用「换机迁移」。原有档案、书签和学习记录会随孩子继续使用。</p>
      </div>
      <p v-else-if="state.state === 'needsPairing'" role="status">请先用设备六位验证码完成身份验证，再回来关联孩子。</p>
      <p v-else-if="state.state === 'needsDedicatedAgent'" role="status">这个智能体下有多台硬件。请选择独立智能体下的设备进行儿童首次设置。</p>
      <p v-else-if="state.state === 'protected'" role="status">该设备已有受保护的关联，请联系档案监护人查看。</p>
      <el-form v-else-if="state.state === 'available'" label-position="top" @submit.native.prevent="save">
        <el-form-item v-if="state.children.length" label="孩子档案">
          <el-radio-group v-model="mode" :disabled="submitting">
            <el-radio label="existing">使用已有档案</el-radio>
            <el-radio label="new">添加孩子</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="mode === 'existing'" label="已有孩子">
          <el-select v-model="childId" placeholder="选择尚未绑定设备的孩子" style="width: 100%" :disabled="submitting">
            <el-option v-for="child in state.children" :key="child.id" :value="child.id" :label="childLabel(child)" />
          </el-select>
        </el-form-item>
        <template v-else>
          <el-form-item v-if="state.families.length > 1" label="家庭">
            <el-select v-model="familyId" placeholder="请选择家庭" style="width: 100%" :disabled="submitting">
              <el-option v-for="family in state.families" :key="family.id" :value="family.id" :label="family.name" />
            </el-select>
          </el-form-item>
          <el-form-item label="孩子昵称" for="device-child-nickname">
            <el-input id="device-child-nickname" v-model="nickname" maxlength="40" :disabled="submitting" />
          </el-form-item>
          <el-form-item label="出生日期" for="device-child-birthdate">
            <el-date-picker id="device-child-birthdate" v-model="birthDate" type="date" value-format="yyyy-MM-dd"
              placeholder="选择日期" :disabled="submitting" />
          </el-form-item>
        </template>
        <el-checkbox v-model="confirmed" :disabled="submitting">我确认监护关系，这台设备专供这个孩子使用</el-checkbox>
      </el-form>
    </div>
    <span slot="footer">
      <el-button size="small" :disabled="submitting" @click="load">刷新状态</el-button>
      <el-button v-if="state.state === 'available'" size="small" type="primary" :disabled="!canSubmit"
        :loading="submitting" @click="save">{{ mode === 'new' ? '添加孩子并绑定' : '绑定已有孩子' }}</el-button>
      <el-button v-else size="small" @click="$emit('update:visible', false)">关闭</el-button>
    </span>
  </el-dialog>
</template>

<script>
import { assignDeviceChild, getChildSetup } from '@/apis/module/childDeviceWorkspace';

export default {
  props: { visible: Boolean, deviceId: String },
  data: () => ({
    state: {}, mode: 'new', childId: '', familyId: '', nickname: '', birthDate: '', confirmed: false,
    error: '', loading: false, submitting: false, epoch: 0
  }),
  computed: {
    selectedChild() { return this.state.children?.find(child => child.id === this.childId); },
    canSubmit() {
      if (this.state.state !== 'available' || this.loading || this.submitting || !this.confirmed) return false;
      return this.mode === 'existing' ? !!this.selectedChild :
        !!(this.nickname.trim() && this.birthDate && (this.state.families.length <= 1 || this.familyId));
    }
  },
  watch: {
    visible(value) { if (value) this.reset(); else this.epoch++; },
    deviceId() { if (this.visible) this.reset(); }
  },
  beforeDestroy() { this.epoch++; },
  methods: {
    childLabel(child) {
      const family = this.state.families.find(item => item.id === child.familyId);
      return this.state.families.length > 1 ? [child.nickname, family?.name].filter(Boolean).join(' · ') : child.nickname;
    },
    reset() {
      this.state = {};
      this.childId = this.familyId = this.nickname = this.birthDate = '';
      this.confirmed = this.submitting = false;
      this.load();
    },
    async load() {
      if (!this.visible || !this.deviceId || this.submitting) return;
      const current = ++this.epoch;
      this.loading = true;
      this.error = '';
      try {
        const state = await getChildSetup(this.deviceId);
        if (current !== this.epoch) return;
        this.state = state;
        this.mode = state.children?.length ? 'existing' : 'new';
        this.familyId = state.families.length === 1 ? state.families[0].id : '';
      } catch (error) {
        if (current === this.epoch) this.error = error.message;
      } finally {
        if (current === this.epoch) this.loading = false;
      }
    },
    async save() {
      if (!this.canSubmit) return;
      const current = ++this.epoch;
      this.submitting = true;
      this.error = '';
      const child = this.mode === 'existing' ? this.selectedChild : null;
      const payload = child ? { childId: child.id, familyId: child.familyId } :
        { familyId: this.familyId, nickname: this.nickname.trim(), birthDate: this.birthDate };
      try {
        const device = await assignDeviceChild(this.deviceId, { ...payload, guardianDeclaration: this.confirmed });
        if (current !== this.epoch) return;
        this.state = { device, state: 'assigned', families: [], children: [] };
        this.$emit('assigned', device);
      } catch (error) {
        if (current === this.epoch) this.error = error.message;
      } finally {
        if (current === this.epoch) this.submitting = false;
      }
    }
  }
};
</script>

<style scoped>
.child-device-setup { min-height: 90px; color: #263d62; text-align: left; }
.child-device-setup p { line-height: 1.7; }
.setup-note { padding: 8px 15px; border-radius: 12px; background: #edf4ff; }
.setup-error { color: #b23939; }
.child-device-setup ::v-deep .el-checkbox__label { white-space: normal; line-height: 1.5; }
</style>

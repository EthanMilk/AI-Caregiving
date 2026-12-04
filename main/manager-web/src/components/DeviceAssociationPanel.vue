<template>
  <section class="association-panel" aria-label="当前关联设备">
    <strong class="association-heading">关联设备</strong>
    <p v-if="!agentId" class="association-muted">当前档案尚未绑定智能体。</p>
    <p v-else-if="loading" class="association-muted">正在核对关联…</p>
    <template v-else-if="!error">
      <p class="association-agent">{{ agentLabel || agentName || '已绑定智能体' }}</p>
      <p v-if="linkedChild" class="association-muted">所属孩子：{{ linkedChild }}</p>
      <el-select v-if="items.length > 1" :value="selectedId" placeholder="选择当前设备" size="small" class="association-picker" @change="chooseDevice">
        <el-option v-for="d in items" :key="d.id" :value="d.id" :label="deviceLabel(d)" />
      </el-select>
      <p v-else-if="items.length" class="association-device">{{ deviceLabel(items[0]) }}</p>
      <p v-else class="association-muted">暂无可查看的绑定设备。</p>
      <small v-if="selectedMac" class="association-muted association-mac">MAC 尾号 {{ selectedMac.slice(-5) }}</small>
    </template>
    <template v-else><p class="association-muted">{{ error }} <el-button type="text" size="mini" @click="load">重试</el-button></p><el-select v-if="items.length" :value="selectedId" placeholder="重新选择设备" size="small" class="association-picker" @change="chooseDevice"><el-option v-for="d in items" :key="d.id" :value="d.id" :label="deviceLabel(d)" /></el-select></template>
  </section>
</template>

<script>
import { associationRequest } from '@/apis/module/associations';
import { rememberContext, requestedContext, resolveDevice, resolveFamilyContext, contextStorageKey } from '@/utils/associationContext.mjs';

export default {
  props: { agentId: String, agentName: String, childId: String, familyId: String, childName: String, authorizedDevices: Array },
  data: () => ({ items: [], agentLabel: '', linkedChild: '', selectedId: '', selectedMac: '', loading: false, error: '', epoch: 0 }),
  watch: {
    agentId: { immediate: true, handler() { this.load(); } }, childId() { this.load(); }, agentName() { this.load(); },
    '$route.query'() { this.load(); },
    authorizedDevices(next, previous) { if (JSON.stringify(next) !== JSON.stringify(previous)) this.load(); }
  },
  beforeDestroy() { this.epoch++; },
  methods: {
    deviceLabel(d) { return d.alias?.trim() || (/^esp[-_]sparkbot$/i.test(d.board || '') ? 'ESP32-S3语音设备' : d.board || '设备') + ' · ' + (d.macAddress || '').slice(-5); },
    async load() {
      const epoch = ++this.epoch, agent = this.agentId, child = this.childId, actor = contextStorageKey(this.$store.state.userInfo), navigation = this.$route.fullPath;
      const wanted = requestedContext(this.$store, this.$route.query);
      const current = () => epoch === this.epoch && agent === this.agentId && child === this.childId && navigation === this.$route.fullPath && actor === contextStorageKey(this.$store.state.userInfo);
      this.items = []; this.agentLabel = ''; this.linkedChild = this.childName || ''; this.selectedId = ''; this.selectedMac = ''; this.error = '';
      if (!agent || wanted.agentId !== agent || (wanted.childId && child && wanted.childId !== child) || (wanted.familyId && this.familyId && wanted.familyId !== this.familyId)) { this.loading = false; return; }
      this.loading = true;
      try {
        const agents = await associationRequest('/agent/list'); if (!current()) return;
        const owned = agents.find(a => a.id === agent);
        let devices;
        if (owned) devices = await associationRequest('/device/bind/' + encodeURIComponent(agent));
        else {
          let permitted = this.authorizedDevices;
          if (!permitted && child) {
            const profile = await associationRequest('/monitor/children/' + encodeURIComponent(child) + '?includeHistory=false');
            if (!current()) return;
            if (profile.id !== child || profile.agentId !== agent || (this.familyId && profile.familyId !== this.familyId)) throw new Error('关联已发生变化，请刷新档案。');
            permitted = profile.devices;
          }
          devices = (permitted || []).map(d => ({ ...d, macAddress: d.macAddress || d.mac_address }));
        }
        if (!current()) return;
        this.agentLabel = owned?.agentName || this.agentName || '家庭关联智能体';
        this.items = devices;
        let related = { familyId: this.familyId || '', childId: child || '' };
        if (!child && owned) {
          const families = await associationRequest('/monitor/families'); if (!current()) return;
          const destination = await resolveFamilyContext(families, { agentId: agent }, id => associationRequest('/monitor/families/' + encodeURIComponent(id)));
          if (!current()) return;
          if (destination.childId) {
            related = { familyId: destination.family.id, childId: destination.childId };
            this.linkedChild = destination.family.children.find(c => c.id === destination.childId)?.nickname || '';
          }
        }
        if (requestedContext(this.$store).agentId !== agent) return;
        const selected = resolveDevice(devices, wanted);
        if (!selected && (wanted.deviceId || wanted.deviceMac)) { this.error = '所选设备已不可用，请从设备列表重新选择。'; return; }
        rememberContext(this.$store, { ...related, agentId: agent });
        if (selected) this.chooseDevice(selected.id);
      } catch (e) { if (current()) this.error = e.message; }
      finally { if (current()) this.loading = false; }
    },
    chooseDevice(id) {
      const device = this.items.find(d => d.id === id);
      if (!device || requestedContext(this.$store).agentId !== this.agentId) return;
      this.selectedId = id; this.selectedMac = device.macAddress || '';
      this.error = '';
      rememberContext(this.$store, { agentId: this.agentId, deviceId: id, deviceMac: this.selectedMac });
    }
  }
};
</script>

<style scoped>
.association-panel{margin-top:18px;padding:15px 13px;border:1px solid #e1e8f6;border-radius:12px;background:#f8faff;text-align:left;overflow-wrap:anywhere}
.association-heading{font-size:13px;color:#23395d}.association-agent{font-size:13px;color:#386bff;margin:9px 0 5px}.association-device{font-size:13px;color:#23395d;line-height:1.7;margin:8px 0 3px}.association-muted{color:#8391aa;font-size:12px;line-height:1.8;margin:6px 0}.association-mac{display:block}.association-picker{width:100%;margin:8px 0}
</style>

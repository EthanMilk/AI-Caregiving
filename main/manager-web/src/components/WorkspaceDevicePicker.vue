<template>
  <div class="workspace-device-picker">
    <label :for="inputId">当前设备</label>
    <select :id="inputId" v-model="selectedDeviceId" :disabled="loading || !items.length">
      <option value="" disabled>{{ loading ? '正在核对设备…' : '请选择设备' }}</option>
      <option v-for="item in items" :key="item.id" :value="item.id">{{ label(item) }}</option>
    </select>
  </div>
</template>

<script>
export default {
  props: {
    inputId: { type: String, required: true },
    items: { type: Array, default: () => [] },
    device: Object,
    loading: Boolean
  },
  computed: {
    selectedDeviceId: {
      get() { return this.device ? this.device.id : ''; },
      set(id) { this.$emit('select', id); }
    }
  },
  methods: {
    label(device) {
      const name = device.alias || device.board || device.agentName || '设备';
      const suffix = device.macAddress?.slice(-5);
      return [name, suffix].filter(Boolean).join(' · ');
    }
  }
};
</script>

<style scoped>
.workspace-device-picker { display: flex; flex-direction: column; align-items: flex-start; gap: 5px; min-width: 0; }
.workspace-device-picker label { color: #596c86; font-size: 12px; }
.workspace-device-picker select {
  box-sizing: border-box; width: 100%; max-width: 270px; min-height: 34px;
  padding: 5px 8px; border: 1px solid #dce3f1; border-radius: 9px;
  background: #fff; color: #263d62; font: inherit; font-size: 13px; text-overflow: ellipsis;
}
</style>

import Vue from 'vue';
import { compileToFunctions, parseComponent } from 'vue-template-compiler';
import { afterEach, expect, it, vi } from 'vitest';
import panelSource from '../src/components/DeviceVoiceConfigPanel.vue?raw';
import roleSource from '../src/views/roleConfig.vue?raw';
import zh from '../src/i18n/zh_CN.js';
import { formatTimestamp } from '../src/utils/deviceTime.mjs';

const panel = parseComponent(panelSource);
const panelOptions = new Function('formatTimestamp',
  panel.script.content.replace(/^import .*$/gm, '').replace('export default', 'return'))(formatTimestamp);
const render = compileToFunctions(panel.template.content);
const list = [];

function show(device, extra = {}) {
  const vm = new Vue({
    ...panelOptions,
    ...render,
    components: { 'el-tag': { render(h) { return h('span', this.$slots.default); } } },
    propsData: { config: { devices: [device] }, ...extra },
    beforeCreate() {
      this.$t = (key, params = {}) => (zh[key] || key).replace(/\{(\w+)\}/g, (_, name) => params[name]);
    }
  }).$mount();
  list.push(vm);
  return vm.$el.textContent;
}

afterEach(() => {
  for (const vm of list.splice(0)) vm.$destroy();
  vi.useRealTimers();
});

const loaded = { version: 8, asr: 'FunASR', llm: 'GLM-4-9B', tts: '硅基流动', voice: 'Diana', loadedAt: 1000 };

it('renders the actual previously loaded values while a saved revision is pending', () => {
  const text = show({ id: 'one', board: 'esp-vocat-s31', presence: 'READY', status: 'PENDING', loaded });
  expect(text).toContain('待生效');
  expect(text).toContain('会话加载版本');
  expect(text).toContain('Diana');
  expect(text).not.toContain('已生效');
});

it('distinguishes a disconnected device with a prior receipt from a currently applied configuration', () => {
  expect(show({ id: 'one', presence: 'DISCONNECTED', status: 'LAST_LOADED', loaded })).toContain('上次加载');
  expect(show({ id: 'one', presence: 'READY', status: 'APPLIED', loaded })).toContain('已生效');
  expect(show({ id: 'one', presence: 'READY', status: 'APPLIED', loaded }, { failed: true })).not.toContain('已生效');
});

it('shows the confirmed hot-switched voice while its session still has the earlier role revision', () => {
  const loadedAt = '1795774088538';
  const playback = { name: 'Claire · 温柔女声', confirmedAt: '1795774141000', matchesSaved: true, currentSession: true };
  const device = { id: 'one', presence: 'READY', status: 'PENDING', loaded: { ...loaded, loadedAt }, playback };
  const text = show(device, { config: { savedVersion: 10, devices: [device] } });
  expect(text).toContain('音色已生效');
  expect(text).toContain('最近播报音色');
  expect(text).toContain(playback.name);
  expect(text).toContain('保存版本 10 将在下次语音会话加载');
  expect(text).toContain(new Date(Number(loadedAt)).toLocaleString());
  expect(text).not.toContain('Invalid Date');
});

it('shows last played voice without confirming it when the connection is stale or the selection differs', () => {
  const device = { id: 'one', presence: 'DISCONNECTED', status: 'PENDING',
    loaded: { ...loaded, loadedAt: 'unknown' },
    playback: { name: 'Claire', confirmedAt: '1795774141000', matchesSaved: false } };
  const text = show(device);
  expect(text).toContain('最近播报音色');
  expect(text).toContain('Claire');
  expect(text).toContain('加载于 -');
  expect(text).not.toContain('音色已生效');
  const lastMatch = { ...device, playback: { ...device.playback, matchesSaved: true, currentSession: false } };
  expect(show(lastMatch)).toContain('上次播报已确认音色');
  expect(show(lastMatch)).not.toContain('音色已生效');
});

it('does not apply a late status reply after changing roles', async () => {
  vi.useFakeTimers();
  const load = vi.fn();
  const script = parseComponent(roleSource).script.content
    .replace(/^import .*$/gm, '').replace('export default', 'return');
  const dependencies = ['HeaderBar', 'FunctionDialog', 'ContextProviderDialog', 'TtsAdvancedSettings',
    'AgentSnapshotDialog', 'VersionFooter', 'DeviceVoiceConfigPanel'];
  const { methods } = new Function('getDeviceVoiceConfig', ...dependencies, script)(load, ...dependencies.map(() => ({})));
  let finishFirst;
  load.mockReturnValueOnce(new Promise(resolve => { finishFirst = resolve; }));
  const vm = { ...methods, $route: { query: { agentId: 'first' } }, deviceVoiceConfigRequest: 0 };
  const oldRequest = vm.refreshDeviceVoiceConfig('first');
  vm.$route.query.agentId = 'second';
  load.mockResolvedValueOnce({ companionName: '当前设备', devices: [] });
  await vm.refreshDeviceVoiceConfig('second');
  finishFirst({ companionName: '旧设备', devices: [] });
  await oldRequest;
  expect(vm.deviceVoiceConfig.companionName).toBe('当前设备');
  expect(vi.getTimerCount()).toBe(1);
});

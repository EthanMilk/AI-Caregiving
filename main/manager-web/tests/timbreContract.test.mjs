import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const timbreApiSource = await readFile(
  new URL('../src/apis/module/timbre.js', import.meta.url),
  'utf8',
);

test('timbre update sends the current sort value to the backend', () => {
  const updateStart = timbreApiSource.indexOf('updateVoice(params, callback)');

  assert.notEqual(updateStart, -1);
  const updateSource = timbreApiSource.slice(updateStart);
  assert.match(updateSource, /\.method\('PUT'\)/);
  assert.match(updateSource, /sort:\s*params\.sort/);
});

test('saving a pet voice leaves newer memory settings intact and verifies the saved voice', async () => {
  const file = await readFile(new URL('../src/views/roleConfig.vue', import.meta.url), 'utf8');
  const script = file.match(/<script>([\s\S]*?)<\/script>/)[1]
    .replace(/^import .*$/gm, '').replace('export default', 'return');
  let submitted;
  let storedVoice = 'claire';
  const notices = [];
  const api = { agent: {
    updateAgentConfig(pet, data, done) {
      assert.equal(pet, 'pet-one');
      submitted = data;
      done({data: {code: 0}});
    },
    getDeviceConfig(pet, done) {
      done({data: {code: 0, data: {ttsVoiceId: storedVoice}}});
    }
  }};
  const deps = ['HeaderBar', 'FunctionDialog', 'ContextProviderDialog', 'TtsAdvancedSettings',
    'AgentSnapshotDialog', 'VersionFooter', 'DeviceVoiceConfigPanel'];
  const {methods} = new Function('Api', 'i18n', ...deps, script)(api, {t:k=>k}, ...deps.map(()=>({})));
  const vm = { ...methods, form:{ttsVoiceId:'diana', summaryMemory:'old summary', model:{memModelId:'no-memory'}},
    currentFunctions:[], currentContextProviders:[], checkedReplacementWordIds:[], dynamicTags:[],
    originalTagNames:[], ttsVoiceTouched:true, ttsLanguageTouched:false, configInteractionBlocked:false,
    $route:{query:{agentId:'pet-one'}}, $message:{success:()=>notices.push('success'),error:()=>notices.push('failed')},
    captureTtsDraft(){return {};}, fetchCurrentVersion(){}, refreshDeviceVoiceConfig(){} };
  vm.savedRoleFields = JSON.parse(JSON.stringify(vm.editableRoleFields()));
  await vm.saveConfig();
  assert.deepEqual(submitted, {ttsVoiceId:'diana'});
  assert.deepEqual(notices, ['failed']);
  assert.equal(vm.ttsVoiceTouched, true);
  storedVoice = 'diana';
  await vm.saveConfig();
  assert.deepEqual(notices, ['failed', 'success']);
  assert.equal(vm.ttsVoiceTouched, false);
});

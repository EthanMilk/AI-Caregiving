import Vue from 'vue';
import { parseComponent } from 'vue-template-compiler';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import source from '../src/components/DeviceDiagnosticsDialog.vue?raw';
import { presenceLabels, presenceType, reasonLabels, faultLabels, outcomeLabels, duration, diagnosticTime } from '../src/utils/deviceDiagnostics.mjs';

const getDeviceDiagnostics=vi.fn();
const script=parseComponent(source).script.content.replace(/^import .*;$/gm,'').replace('export default','return');
const component=new Function('CameraPreview','getDeviceDiagnostics','presenceLabels','presenceType','reasonLabels','faultLabels','outcomeLabels','duration','diagnosticTime',script)({},getDeviceDiagnostics,presenceLabels,presenceType,reasonLabels,faultLabels,outcomeLabels,duration,diagnosticTime);
let vm;
beforeEach(()=>{vi.useFakeTimers();getDeviceDiagnostics.mockReset();vm=new Vue({...component,propsData:{visible:false,mac:'30:ed:a0:2b:76:d0',childId:''}});});
afterEach(()=>{vm.$destroy();vi.useRealTimers();});

describe('device diagnostics reliability',()=>{
  it('does not describe expired or unavailable evidence as online',()=>{
    expect(presenceLabels.STALE).toBe('连接待确认');expect(presenceType('STALE')).toBe('warning');
    expect(presenceLabels.UNAVAILABLE).toBe('暂无法确认');expect(presenceLabels.DISCONNECTED).toBe('语音未连接');
  });
  it('keeps missing measurements distinct from a measured zero',()=>{expect(duration(null)).toBe('—');expect(duration(0)).toBe('0.00 秒');expect(duration('bad')).toBe('—');});
  it('ignores a response arriving after the dialog was closed',async()=>{
    let resolve;getDeviceDiagnostics.mockReturnValue(new Promise(r=>{resolve=r;}));vm.visible=true;await Vue.nextTick();
    vm.visible=false;await Vue.nextTick();resolve({mac:'old-device'});await Promise.resolve();
    expect(vm.data).toBe(null);expect(vm.loading).toBe(false);
  });
  it('clears old data and ignores the old response when switching devices',async()=>{
    let resolve;getDeviceDiagnostics.mockReturnValueOnce(new Promise(r=>{resolve=r;})).mockResolvedValueOnce({mac:'new-device'});
    vm.visible=true;await Vue.nextTick();vm.mac='30:ed:a0:2b:76:d1';await Vue.nextTick();await Promise.resolve();
    resolve({mac:'old-device'});await Promise.resolve();expect(vm.data.mac).toBe('new-device');
  });
  it('uses the family-authorized endpoint context when opened from a child profile',async()=>{
    getDeviceDiagnostics.mockResolvedValue({presence:'READY'});vm.childId='child';vm.visible=true;await Vue.nextTick();await Promise.resolve();
    expect(getDeviceDiagnostics).toHaveBeenLastCalledWith('30:ed:a0:2b:76:d0','child');
  });
  it('stops background polling after destruction',async()=>{
    getDeviceDiagnostics.mockResolvedValue({presence:'READY'});vm.visible=true;await Vue.nextTick();await Promise.resolve();
    const count=getDeviceDiagnostics.mock.calls.length;vm.$destroy();await vi.advanceTimersByTimeAsync(15000);
    expect(getDeviceDiagnostics).toHaveBeenCalledTimes(count);
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import Vue from 'vue';
import fs from 'node:fs';

const source=fs.readFileSync('src/components/AddDeviceDialog.vue','utf8');
const script=source.match(/<script>([\s\S]*?)<\/script>/)[1].replace(/^import .*;\s*$/gm,'').replace('export default','return');
const Api={device:{bindDevice:vi.fn(),getOnboardingStatus:vi.fn(),getPrimaryContext:vi.fn(),replaceDevice:vi.fn(),cancelReplacement:vi.fn()}};
const component=new Function('Api','CustomDialog','contextStorageKey',script)(Api,{},u=>String(u?.id||''));
let vm;
beforeEach(()=>{
  vi.useFakeTimers();Object.values(Api.device).forEach(fn=>fn.mockReset());
  vm=new Vue({...component,propsData:{visible:true,agentId:'agent'}});
  vm.$store={state:{userInfo:{id:'owner'}}};vm.$message={error:vi.fn(),success:vi.fn()};
  vm.$t=key=>key;
  vm.primaryContext={childLinked:false};
});
afterEach(()=>{vm.$destroy();vi.useRealTimers();});

describe('device enrollment completion and stale responses',()=>{
  it('rejects malformed codes and suppresses duplicate submissions',()=>{
    vm.deviceCode='abc';vm.confirm();expect(Api.device.bindDevice).not.toHaveBeenCalled();
    vm.deviceCode=' 123456 ';vm.confirm();vm.confirm();expect(Api.device.bindDevice).toHaveBeenCalledTimes(1);
  });
  it('does not report a database binding as completed device authentication',()=>{
    vm.deviceCode='123456';vm.confirm();
    Api.device.bindDevice.mock.calls[0][2]({data:{code:0,data:{mac:'1c:29:04:d1:32:3a',status:'WAITING_FOR_DEVICE'}}});
    Api.device.getOnboardingStatus.mock.calls[0][1]({data:{code:0,data:{authenticated:false}}});
    expect(vm.completed).toBe(false);expect(vm.stage).toContain('等待设备');expect(vm.$message.success).not.toHaveBeenCalled();
  });
  it('marks only the server-confirmed credential as authenticated and cancels timers on completion',async()=>{
    vm.pendingMac='1c:29:04:d1:32:3a';vm.checkStatus();
    Api.device.getOnboardingStatus.mock.calls[0][1]({data:{code:0,data:{authenticated:true,voiceConnected:true,status:'VOICE_READY'}}});
    expect(vm.completed).toBe(true);expect(vm.stage).toContain('语音连接已完成');
    const count=Api.device.getOnboardingStatus.mock.calls.length;
    await vi.advanceTimersByTimeAsync(15000);expect(Api.device.getOnboardingStatus).toHaveBeenCalledTimes(count);
  });
  it('keeps waiting when identity is verified but voice has not connected',()=>{
    vm.pendingMac='1c:29:04:d1:32:3a';vm.checkStatus();
    Api.device.getOnboardingStatus.mock.calls[0][1]({data:{code:0,data:{authenticated:true,voiceConnected:false}}});
    expect(vm.completed).toBe(false);expect(vm.stage).toContain('确认语音连接');expect(vm.$message.success).not.toHaveBeenCalled();
  });
  it('ignores binding responses after closure or agent changes',async()=>{
    vm.deviceCode='123456';vm.confirm();const late=Api.device.bindDevice.mock.calls[0][2];
    vm.visible=false;await Vue.nextTick();late({data:{code:0,data:{mac:'old'}}});
    expect(vm.pendingMac).toBe('');expect(Api.device.getOnboardingStatus).not.toHaveBeenCalled();
  });
  it('does not apply a previous account response',()=>{
    vm.pendingMac='1c:29:04:d1:32:3a';vm.checkStatus();
    vm.$store.state.userInfo.id='other';
    Api.device.getOnboardingStatus.mock.calls[0][1]({data:{code:0,data:{authenticated:true}}});
    expect(vm.completed).toBe(false);expect(vm.$message.success).not.toHaveBeenCalled();
  });
  it('stops retry polling when destroyed',async()=>{
    vm.pendingMac='1c:29:04:d1:32:3a';vm.checkStatus();
    Api.device.getOnboardingStatus.mock.calls[0][2]({});
    vm.$destroy();await vi.advanceTimersByTimeAsync(15000);
    expect(Api.device.getOnboardingStatus).toHaveBeenCalledTimes(1);
  });
  it('loads primary context before accepting a bind',()=>{
    vm.primaryContext=null;vm.deviceCode='123456';vm.confirm();
    expect(Api.device.getPrimaryContext).toHaveBeenCalledTimes(1);expect(Api.device.bindDevice).not.toHaveBeenCalled();
  });
  it('requires deliberate replacement confirmation and sends the reviewed primary generation',()=>{
    vm.replacement=true;vm.primaryContext={childLinked:true,primaryMac:'02:00:00:00:01:01',generation:7};vm.deviceCode='123456';
    vm.confirm();expect(Api.device.replaceDevice).not.toHaveBeenCalled();
    vm.replaceConfirmed=true;vm.confirm();
    expect(Api.device.replaceDevice).toHaveBeenCalledWith('agent','123456',{
      expectedPrimaryMac:'02:00:00:00:01:01',expectedGeneration:7,confirmed:true
    },expect.any(Function),expect.any(Function));
    expect(Api.device.bindDevice).not.toHaveBeenCalled();
  });
  it('keeps a replacement pending until the real device authenticates and opens voice',()=>{
    vm.replacement=true;vm.primaryContext={childLinked:true,primaryMac:'old',generation:1};vm.replaceConfirmed=true;vm.deviceCode='123456';vm.confirm();
    Api.device.replaceDevice.mock.calls[0][3]({data:{code:0,data:{mac:'new'}}});
    Api.device.getOnboardingStatus.mock.calls[0][1]({data:{code:0,data:{authenticated:false,voiceConnected:false}}});
    expect(vm.completed).toBe(false);expect(vm.$message.success).not.toHaveBeenCalled();
    vm.checkStatus();Api.device.getOnboardingStatus.mock.calls[1][1]({data:{code:0,data:{authenticated:true,voiceConnected:true}}});
    expect(vm.completed).toBe(true);expect(vm.stage).toContain('档案已保留');
  });
  it('never reports a child binding complete when the device receipt is missing',()=>{
    vm.primaryContext={childLinked:true};vm.deviceCode='123456';vm.confirm();
    Api.device.bindDevice.mock.calls[0][2]({data:{code:0,data:{status:'BOUND'}}});
    expect(vm.completed).toBe(false);expect(vm.$message.success).not.toHaveBeenCalled();expect(vm.stage).toContain('回执');
  });
  it('ignores primary-context responses after switching accounts',()=>{
    vm.loadContext();vm.$store.state.userInfo.id='other';
    Api.device.getPrimaryContext.mock.calls[0][1]({data:{code:0,data:{childLinked:true,primaryMac:'private'}}});
    expect(vm.primaryContext).toBe(null);
  });
  it('does not submit another replacement while cancellation is pending',()=>{
    vm.primaryContext={childLinked:true,primaryMac:'old',generation:1,pending:{id:'request'}};
    vm.cancelTransfer();vm.confirm();
    expect(Api.device.cancelReplacement).toHaveBeenCalledWith('agent',{transferId:'request',expectedGeneration:1},expect.any(Function),expect.any(Function));
    expect(Api.device.bindDevice).not.toHaveBeenCalled();expect(Api.device.replaceDevice).not.toHaveBeenCalled();
  });
});

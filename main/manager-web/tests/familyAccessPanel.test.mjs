import Vue from 'vue';
import {parseComponent} from 'vue-template-compiler';
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest';
import source from '../src/components/FamilyAccessPanel.vue?raw';
import {memberRoleLabel,operationLabel} from '../src/utils/workspacePresentation.mjs';
const request=vi.fn();
const script=parseComponent(source).script.content.replace(/^import .*;$/gm,'').replace('export default','return');
const component=new Function('request','memberRoleLabel','operationLabel',script)(request,memberRoleLabel,operationLabel);
let vm;
function deferred(){let resolve;return {promise:new Promise(done=>{resolve=done;}),resolve};}
beforeEach(()=>{request.mockReset();vm=new Vue({...component,propsData:{childId:'child'}});vm.$message={error:vi.fn(),success:vi.fn()};vm.$confirm=vi.fn().mockResolvedValue('confirm');});
afterEach(()=>vm.$destroy());
describe('pet settings member access',()=>{
  it('resolves the selected child through authenticated metadata before loading members',async()=>{
    request.mockImplementation(async path=>path.startsWith('/children/')?{familyId:'family'}:{id:'family',role:'OWNER',children:[{id:'child'}],members:[{userId:'7',username:'家长',role:'OWNER'}]});
    await vm.load();expect(request.mock.calls.map(call=>call[0])).toEqual(['/children/child?includeHistory=false','/families/family']);expect(vm.isOwner).toBe(true);expect(vm.actorLabel(7)).toBe('家长');expect(vm.actorLabel(null)).toBe('设备／系统');
  });
  it('rejects changed associations instead of showing another child members',async()=>{
    request.mockImplementation(async path=>path.startsWith('/children/')?{familyId:'family'}:{id:'family',role:'OWNER',children:[{id:'other'}],members:[{username:'不应显示'}]});
    await vm.load();expect(vm.family).toBe(null);expect(vm.error).toContain('关联已发生变化');
  });
  it('does not issue writes or fetch audit records for a read-only member',async()=>{
    vm.family={id:'family',role:'VIEWER',children:[{id:'child'}],members:[]};
    await vm.invite();await vm.remove({userId:8,role:'GUARDIAN'});await vm.loadAudit();expect(request).not.toHaveBeenCalled();
  });
  it('does not remove a member after selection changes during confirmation',async()=>{
    vm.family={id:'family',role:'OWNER',members:[]};const confirm=deferred();vm.$confirm=()=>confirm.promise;
    const operation=vm.remove({userId:8,role:'GUARDIAN'});vm.epoch++;confirm.resolve();await operation;
    expect(request).not.toHaveBeenCalled();
  });
  it('discards late members and logs when their panel is closed',async()=>{
    const pending=deferred();request.mockReturnValue(pending.promise);const operation=vm.load();vm.$destroy();pending.resolve({familyId:'old'});await operation;
    expect(request).toHaveBeenCalledTimes(1);expect(vm.family).toBe(null);
  });
  it('clears old audit data when refreshing is denied',async()=>{
    vm.family={id:'family',role:'OWNER',members:[]};vm.audits=[{action:'CHAT_VIEWED'}];request.mockRejectedValue(new Error('无权访问'));
    await vm.loadAudit();expect(vm.audits).toEqual([]);expect(vm.auditError).toBe('无权访问');expect(vm.auditLoading).toBe(false);
  });
});

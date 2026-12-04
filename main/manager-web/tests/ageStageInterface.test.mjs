import { needsChildSelection } from '../src/utils/workspacePresentation.mjs';
import Vue from 'vue';
import { parseComponent } from 'vue-template-compiler';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import source from '../src/views/MonitorManagement.vue?raw';
import { requestedContext,rememberContext,resolveFamilyContext } from '../src/utils/associationContext.mjs';
import { requestedAgeStage,rememberAgeStage,ageStagePath } from '../src/utils/ageStages.mjs';
import { freezeReport,sameReport } from '../src/utils/reportPresentation.mjs';
const request=vi.fn();
const script=parseComponent(source).script.content.replace(/^import .*;$/gm,'').replace('export default','return');
const component=new Function('HeaderBar','MonitorReportCard','DeviceDiagnosticsDialog','AgeStagePanel','request','api','WorkspaceDevicePicker','requestedContext','rememberContext','resolveFamilyContext','MonitorConversation','requestedAgeStage','rememberAgeStage','ageStagePath','freezeReport','sameReport','needsChildSelection',script)({}, {}, {}, {},request,{}, {},requestedContext,rememberContext,resolveFamilyContext,{},requestedAgeStage,rememberAgeStage,ageStagePath,freezeReport,sameReport,needsChildSelection);
let vm;
beforeEach(()=>{
  request.mockReset();vm=new Vue(component);vm.childId='child';vm.familyId='family';vm.family={members:[{userId:7,role:'OWNER'}]};
  vm.child={role:'OWNER',state:'ACTIVE',cloudConsent:1,shareEvidence:1,retentionDays:30,safetyContactId:7,currentAgeStage:'10-13',selectedAgeStage:'10-13',consentScope:{cloud:true,childNotice:true,wakeStart:true},stats:{},reports:[],sessions:[],feedback:[]};
  vm.$message={success:vi.fn(),error:vi.fn()};vm.$confirm=vi.fn().mockResolvedValue('confirm');vm.afterChange=vi.fn().mockResolvedValue(true);
});
afterEach(()=>vm.$destroy());
describe('age-stage isolation and simplified consent',()=>{
  it('retiring a stage selection discards the old in-flight data and closes its report',async()=>{
    const pending=[];request.mockImplementation(()=>new Promise(resolve=>pending.push(resolve)));
    const old=vm.refreshChild();vm.reportDetailVisible=true;vm.reportDetailChildId='child';vm.reportDetail={id:'old'};
    const current=vm.selectAgeStage('3-5');
    pending.slice(3).forEach((resolve,i)=>resolve(i===0?{nickname:'历史资料',currentAgeStage:'10-13',selectedAgeStage:'3-5',historical:true,feedback:[]}:{list:[],total:0,page:1}));
    await current;
    pending.slice(0,3).forEach((resolve,i)=>resolve(i===0?{nickname:'过期响应',feedback:[]}:{list:[],total:5,page:1}));
    await old;expect(vm.child.nickname).toBe('历史资料');expect(vm.child.currentAgeStage).toBe('10-13');expect(vm.reportDetailVisible).toBe(false);
  });
  it('unchanged polling preserves the immutable report object and its reading state',async()=>{
    const report={id:'r',body:{observations:[{text:'完整原文'}]}};
    vm.child.reports=[report];vm.openReportDetail(report);const original=vm.reportDetail;
    request.mockImplementation(async path=>path.includes('/reports?')?{list:[JSON.parse(JSON.stringify(report))],page:1,total:1}:path.includes('/sessions?')?{list:[],page:1,total:0}:{...vm.child});
    await vm.refreshChild(false);expect(vm.reportDetail).toBe(original);expect(Object.isFrozen(vm.reportDetail.body)).toBe(true);
  });
  it('saving within the existing consent scope requires no repeated checkboxes',async()=>{
    vm.openConsent();await vm.saveConsent();expect(vm.$confirm).not.toHaveBeenCalled();
    expect(request).toHaveBeenCalledWith('/children/child/consent','PUT',expect.objectContaining({enabled:true,shareEvidence:true}));
    expect(request.mock.calls[0][2].confirmed).toBeUndefined();
  });
  it('canceling an expanded sharing scope sends no update',async()=>{
    vm.openConsent();vm.consentForm.retentionDays=90;vm.$confirm.mockRejectedValue('cancel');await vm.saveConsent();expect(request).not.toHaveBeenCalled();
  });
  it('an accepted expansion records explicit confirmation',async()=>{
    vm.openConsent();vm.consentForm.retentionDays=90;await vm.saveConsent();
    expect(vm.$confirm).toHaveBeenCalledOnce();expect(request).toHaveBeenCalledWith('/children/child/consent','PUT',expect.objectContaining({confirmed:true,retentionDays:90}));
  });
});

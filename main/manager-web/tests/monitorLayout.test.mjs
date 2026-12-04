import { needsChildSelection } from '../src/utils/workspacePresentation.mjs';
import { requestedAgeStage, rememberAgeStage, ageStagePath } from '../src/utils/ageStages.mjs';
import { freezeReport, sameReport } from '../src/utils/reportPresentation.mjs';
import Vue from 'vue';
import { parseComponent } from 'vue-template-compiler';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import source from '../src/views/MonitorManagement.vue?raw';
import { requestedContext, rememberContext, resolveFamilyContext } from '../src/utils/associationContext.mjs';

// Exercise the real view's action and display state without mounting Element UI.
// Rendered tabs, dialogs and responsive layout can also be checked in the browser.
const request = vi.fn();
const script = parseComponent(source).script.content.replace(/^import .*;$/gm, '').replace('export default', 'return');
const component = new Function('HeaderBar', 'MonitorReportCard', 'DeviceDiagnosticsDialog', 'AgeStagePanel', 'request', 'api', 'WorkspaceDevicePicker', 'requestedContext', 'rememberContext', 'resolveFamilyContext', 'MonitorConversation', 'requestedAgeStage', 'rememberAgeStage', 'ageStagePath', 'freezeReport', 'sameReport', 'needsChildSelection', script)({}, {}, {}, {}, request, {}, {}, requestedContext, rememberContext, resolveFamilyContext, {}, requestedAgeStage, rememberAgeStage, ageStagePath, freezeReport, sameReport, needsChildSelection);
let vm;
beforeEach(() => {
  vm = new Vue(component);
  vm.child = { role: 'OWNER', activePlanId: 'current', sessions: [], plans: [], stats: {} };
  vm.childId = 'child';
  vm.$message = { error: vi.fn(), success: vi.fn() };
});
afterEach(() => { vm.$destroy(); request.mockReset(); });

describe('monitor interface action parity', () => {
  it.each(['OWNER', 'GUARDIAN'])('routes both relocated data actions through the existing confirmation flow for %s', role => {
    vm.child.role = role;
    const erase = vi.spyOn(vm, 'eraseData').mockResolvedValue();
    vm.handleDataAction('clear');
    vm.handleDataAction('delete');
    expect(erase.mock.calls).toEqual([[false], [true]]);
    expect(request).not.toHaveBeenCalled();
  });
  it('keeps data operations unavailable to a read-only member', () => {
    vm.child.role = 'VIEWER';
    const erase = vi.spyOn(vm, 'eraseData');
    expect(vm.canWrite).toBe(false);
    vm.handleDataAction('clear'); vm.handleDataAction('delete');
    expect(erase).not.toHaveBeenCalled();
  });
  it('ignores a stale menu selection while another operation is busy', () => {
    vm.busy = true;
    const erase = vi.spyOn(vm, 'eraseData');
    vm.handleDataAction('delete');
    expect(erase).not.toHaveBeenCalled();
  });
  it('does not map an unknown menu command to deletion', () => {
    const erase = vi.spyOn(vm, 'eraseData');
    vm.handleDataAction('unexpected');
    expect(erase).not.toHaveBeenCalled();
  });
  it('places the active plan first while retaining every plan and its original state order', () => {
    vm.child.plans = [{ id: 'draft', status: 'DRAFT' }, { id: 'current', status: 'PUBLISHED', expiresAt: '2099-01-01' }, { id: 'history', status: 'ARCHIVED' }];
    expect(vm.planRows.map(p => p.id)).toEqual(['current', 'draft', 'history']);
    expect(vm.child.plans.map(p => p.id)).toEqual(['draft', 'current', 'history']);
  });
  it('does not hide plans when no active plan exists', () => {
    vm.child.activePlanId = null;
    vm.child.plans = [{ id: 'draft', status: 'DRAFT' }, { id: 'history', status: 'PAUSED' }];
    expect(vm.planRows.map(p => p.id)).toEqual(['draft', 'history']);
  });
  it('keeps expired plans in history for republishing', () => {
    vm.child.plans = [{ id: 'current', status: 'PUBLISHED', expiresAt: '2000-01-01' }];
    expect(vm.currentPlan).toBeUndefined();
    expect(vm.planRows[0]).toMatchObject({ id: 'current' });
    expect(vm.planLabel(vm.planRows[0])).toBe('已到期');
  });
  it('opens a draft from a report and closes after saving it through the existing API', async () => {
    const refresh = vi.spyOn(vm, 'refreshChild').mockResolvedValue(true);
    vm.reportDetailVisible = true;
    await vm.openCurrentPlans();
    expect(vm.tab).toBe('plans');
    expect(vm.reportDetailVisible).toBe(false);
    expect(vm.dialog).toBe('plan');
    vm.planForm.days = 10;
    await vm.savePlan();
    expect(request).toHaveBeenCalledWith('/children/child/plans', 'POST', { goal: 'EXPRESSION', style: 'GENTLE', days: 10 });
    expect(vm.dialog).toBe('');
    expect(refresh).toHaveBeenCalledOnce();
  });
  it('keeps a failed draft available for correction and leaves historical plans read-only', async () => {
    vm.openPlanEditor();
    vm.planForm.days = 12;
    request.mockRejectedValue(new Error('保存失败'));
    await vm.savePlan();
    expect(vm.dialog).toBe('plan');
    expect(vm.planForm.days).toBe(12);
    vm.closeDialog();
    Vue.set(vm.child, 'historical', true);
    vm.openPlanEditor();
    expect(vm.dialog).toBe('');
  });
  it('routes overview links to the corresponding message or follow-up filter', () => {
    vm.openMessageWorkspace('alerts');
    expect(vm.tab).toBe('reminders');
    expect(vm.messageKind).toBe('alerts');
    vm.openMessageWorkspace('REPORT');
    expect(vm.tab).toBe('inbox');
    expect(vm.messageType).toBe('REPORT');
    expect(vm.messageKind).toBe('');
  });
  it('presents all existing feedback across compact pages without discarding any content', () => {
    vm.child.feedback=Array.from({length:12},(_,i)=>({id:String(i),content:'完整反馈'+i}));
    const seen=[];
    for(let page=1;page<=3;page++){vm.feedbackPage=page;seen.push(...vm.visibleFeedback.map(f=>f.id));}
    expect(seen).toEqual(vm.child.feedback.map(f=>f.id));expect(vm.child.feedback[0].content).toBe('完整反馈0');
  });
  it('does not expose observation text in the summary of a restricted report', () => {
    const report={body:{restricted:true,observations:[{title:'不得展示的线索',text:'不得展示的内容'}]}};
    expect(vm.reportExcerpt(report)).not.toContain('不得展示');
    expect(vm.reportTitle(report)).toContain('指定联系人');
  });
});

it('opens an exact report message in its source age stage',async()=>{
 vm.child.selectedAgeStage='10-13';
 const select=vi.spyOn(vm,'selectAgeStage').mockResolvedValue(true);
 const open=vi.spyOn(vm,'openLinkedReport').mockResolvedValue();
 await vm.openSupportSource({sourceType:'REPORT',sourceId:'older-report',sourceAgeStage:'6-9'});
 expect(select).toHaveBeenCalledWith('6-9');
 expect(open).toHaveBeenCalledWith('older-report');
});
it('keeps a plan creation request until the asynchronous panel mounts',async()=>{
 vm.child.historical=false;vm.reportDetailVisible=true;
 await vm.openCompanionDraft();
 expect(vm.tab).toBe('plans');expect(vm.reportDetailVisible).toBe(false);expect(vm.draftRequest).toBeGreaterThan(0);expect(vm.dialog).toBe('');
});

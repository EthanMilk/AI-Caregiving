import Vue from 'vue';
import {parseComponent,compileToFunctions} from 'vue-template-compiler';
import {afterEach,beforeEach,expect,it,vi} from 'vitest';
import overviewSource from '../src/components/MonitorOverview.vue?raw';
import supportSource from '../src/components/MonitorSupportPanel.vue?raw';
import {buildReportFocus} from '../src/utils/reportFocus.mjs';
const request=vi.fn();
function component(source,params,args){const parsed=parseComponent(source);return {...new Function(...params,parsed.script.content.replace(/^import .*;$/gm,'').replace('export default','return'))(...args),...compileToFunctions(parsed.template.content)};}
const Overview=component(overviewSource,['monitorRequest','buildReportFocus'],[request,buildReportFocus]);
const Support=component(supportSource,['request'],[request]);
const child={role:'OWNER',shareEvidence:1,state:'ACTIVE',policyVersion:1,plans:[],stats:{},safetyContactId:'p'};
let mounted=[];
function mount(C,props={}){const components=Object.fromEntries(['el-button','el-dialog','el-select','el-option','el-form','el-form-item','el-input','el-input-number','el-radio-group','el-radio','el-date-picker','el-pagination','el-switch'].map(name=>[name,{render(h){return h('div',this.$slots.default);}}]));const vm=new Vue({...C,components,propsData:{childId:'child',child:{...child},...props}}).$mount();mounted.push(vm);return vm;}
const empty={report:null,quote:null,currentPlan:null,timeline:[],unread:0};
const tick=async()=>{await Vue.nextTick();await Promise.resolve();await Vue.nextTick();};
beforeEach(()=>{request.mockReset();request.mockResolvedValue({list:[],total:0,page:1});});
afterEach(()=>{mounted.forEach(v=>v.$destroy());mounted=[];});
it('discards the prior child response after switching profiles',async()=>{
 let complete;request.mockResolvedValue(empty);request.mockImplementationOnce(()=>new Promise(resolve=>complete=resolve));
 const vm=mount(Overview);vm.childId='other';await tick();
 request.mockResolvedValue(empty);await vm.load();complete({...empty,unread:91});await tick();
 expect(vm.data.unread).toBe(0);expect(request).toHaveBeenCalledWith('/children/other/workspace/overview?ageStage=current&days=7');
});
it('removes overview content when permission changes or the query fails',async()=>{
 request.mockResolvedValue(empty);const vm=mount(Overview);await tick();
 let complete;request.mockImplementationOnce(()=>new Promise(resolve=>complete=resolve));
 vm.child={...child,role:'VIEWER',shareEvidence:0};await tick();expect(vm.data).toBeNull();
 complete(empty);await tick();request.mockRejectedValue(new Error('范围已变化'));await vm.load();
 expect(vm.data).toBeNull();expect(vm.error).toBe('范围已变化');
});
it('loads full history from the requested page and keeps the returned total',async()=>{
 request.mockResolvedValue({list:[{id:'review-45',state:'PENDING'}],total:'77',page:8});
 const vm=mount(Support,{mode:'reviews'});await vm.load(8);
 expect(vm.reviews[0].id).toBe('review-45');expect(vm.total).toBe(77);expect(vm.page).toBe(8);
 expect(request.mock.calls.some(([url])=>url.includes('page=8&limit=6'))).toBe(true);
});
it('does not reopen a draft when an old request finishes after access changes',async()=>{
 const vm=mount(Support);await tick();let complete;
 request.mockImplementationOnce(()=>new Promise(resolve=>complete=resolve));
 const pending=vm.fromReport('r');vm.child={...child,role:'VIEWER',policyVersion:2};await tick();
 complete({spec:{steps:['不应显示的旧草稿']}});await pending;
 expect(vm.editor).toBe(false);expect(vm.draft).toBeNull();
});
it('applies a chosen preset only when requested and saves actual separate steps',async()=>{
 const vm=mount(Support);await tick();vm.newDraft();const original=vm.draft.spec.invitation;
 vm.draft.goal='FRIENDSHIP';expect(vm.draft.spec.invitation).toBe(original);
 vm.applyPreset();expect(vm.draft.spec.invitation).toContain('同伴');
 vm.stepsText='先问问孩子\n尊重是否继续';await vm.save();
 expect(request).toHaveBeenCalledWith('/children/child/plans','POST',expect.objectContaining({spec:expect.objectContaining({steps:['先问问孩子','尊重是否继续']})}));
});
it('keeps phase review anchoring independent from unrelated newer reviews',async()=>{
 const vm=mount(Support,{mode:'reviews',planId:'plan-old',sourceReviewId:'review-old'});await tick();
 const url=request.mock.calls[0][0];expect(url).toContain('&planId=plan-old');expect(url).toContain('&anchor=review-old');
});


it('opens a draft when the lazily mounted panel receives an initial creation request',async()=>{
 const vm=mount(Support,{startDraft:1});await tick();
 expect(vm.editor).toBe(true);expect(vm.draft.spec.steps.length).toBeGreaterThan(0);
});
it('uses the same Beijing time for overview and message timestamps with different offsets',()=>{
 for(const C of [Overview,Support]){
  expect(C.methods.date('2026-11-16T07:20:00Z')).toContain('15:20');
  expect(C.methods.date('2026-11-16T15:20:00+08:00')).toContain('15:20');
 }
});

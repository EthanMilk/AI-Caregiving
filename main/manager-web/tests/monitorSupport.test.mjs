import Vue from 'vue';
import { parseComponent, compileToFunctions } from 'vue-template-compiler';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import source from '../src/components/MonitorSupportPanel.vue?raw';
const request=vi.fn();
const parsed=parseComponent(source);
const component={...new Function('request',parsed.script.content.replace(/^import .*;$/gm,'').replace('export default','return'))(request),...compileToFunctions(parsed.template.content)};
const child={role:'OWNER',state:'ACTIVE',policyVersion:1,plans:[{id:'plan',goal:'EXPRESSION',style:'GENTLE',days:7,status:'PUBLISHED',publishedAt:'2026-11-16',spec:{title:'练习表达',invitation:'愿意试试吗',steps:['说一句需要'],stopRule:'随时停止',parentSupport:'先听',frequencyDays:1},progress:{state:'ACTIVE',stepIndex:0},activity:[]}]};
let wrappers=[];
function mountPanel(mode='plans'){
 const names=['el-switch','el-pagination','el-dialog','el-button','el-form','el-form-item','el-input','el-select','el-option','el-radio','el-radio-group','el-input-number','el-date-picker'];
 const components=Object.fromEntries(names.map(name=>[name,{render(h){return h('div',this.$slots.default);}}]));
 const vm=new Vue({...component,components,propsData:{childId:'child',child,mode}}).$mount();
 const emitted={};for(const event of ['changed','show-plan'])vm.$on(event,(...args)=>{(emitted[event] ||= []).push(args);});
 const wrapper={vm,text:()=>vm.$el.textContent,emitted:(name)=>name?emitted[name]:emitted,destroy:()=>vm.$destroy(),async setProps(props){Object.assign(vm,props);await Vue.nextTick();}};wrappers.push(wrapper);return wrapper;
}
beforeEach(()=>{request.mockReset();request.mockResolvedValue([]);});
afterEach(()=>{wrappers.forEach(w=>w.destroy());wrappers=[];});

it('copies published steps into a draft instead of editing an active plan',async()=>{const w=mountPanel();w.vm.edit(child.plans[0]);await Vue.nextTick();expect(w.vm.draft.planId).toBeUndefined();expect(w.vm.stepsText).toBe('说一句需要');w.vm.stepsText='说一句需要\n选择是否继续';await w.vm.save();expect(request).toHaveBeenCalledWith('/children/child/plans','POST',expect.objectContaining({spec:expect.objectContaining({steps:['说一句需要','选择是否继续']})}));expect(w.emitted('changed')).toBeTruthy();});
it('preserves the editable draft and displays a failed save',async()=>{const w=mountPanel();w.vm.newDraft();request.mockRejectedValue(new Error('请使用温和内容'));await w.vm.save();expect(w.vm.editor).toBe(true);expect(w.vm.editorError).toBe('请使用温和内容');expect(w.vm.busy).toBe(false);});
it('renders missing comparison evidence explicitly and opens a parent-reviewed adjustment',async()=>{request.mockResolvedValue([{id:'review',planId:'plan',state:'DONE',body:{comparison:{beforeChildMessages:0,afterChildMessages:2,canCompare:false},observations:[],parentActions:[]}}]);const w=mountPanel('reviews');await Vue.nextTick();await Vue.nextTick();expect(w.text()).toContain('缺少前后材料');w.vm.adjust('plan');expect(w.vm.editor).toBe(true);expect(w.vm.draft.planId).toBeUndefined();});
it('a reader cannot open or generate plan drafts',async()=>{const w=mountPanel();await w.setProps({child:{...child,role:'VIEWER'}});await w.vm.fromReport('report');expect(w.vm.editor).toBe(false);expect(w.text()).not.toContain('制定具体方案');});

it('previews all four directions without writing and uses the selected invitation for the new draft', async () => {
  const {vm}=mountPanel();
  const cards=Array.from(vm.$el.querySelectorAll('.plan-direction'));
  const previews=[];
  for(const card of cards){
    card.click();
    await Vue.nextTick();
    expect(card.getAttribute('aria-pressed')).toBe('true');
    previews.push(vm.$el.querySelector('#plan-opening-invitation').textContent);
  }
  expect(cards).toHaveLength(4);
  expect(new Set(previews).size).toBe(4);
  expect(vm.editor).toBe(false);
  expect(request.mock.calls.every(([,method])=>!method)).toBe(true);
  vm.newDraft();
  expect(vm.draft.goal).toBe('ROUTINE');
  expect(previews.at(-1)).toBe('“'+vm.draft.spec.invitation+'”');
});

it('keeps the saved draft and publication as separate actions on the exact server record', async () => {
  const w=mountPanel();
  const vm=w.vm;
  const draftPlan={...child.plans[0],id:'saved',status:'DRAFT',revision:3};
  request.mockImplementation((path, method)=>Promise.resolve(
    method==='POST' ? {id:'saved'} : {list:[draftPlan],total:1,page:1},
  ));
  vm.newDraft();
  vm.draft.spec.title='自定义草稿';
  await vm.save();
  expect(w.emitted('show-plan')).toEqual([['saved']]);
  const writes=()=>request.mock.calls.filter(([,method])=>method==='POST');
  expect(writes().map(([path])=>path)).toEqual(['/children/child/plans']);
  vm.publish(draftPlan);
  vm.cancelPublication();
  expect(writes()).toHaveLength(1);
  vm.publish(draftPlan);
  await vm.confirmPublication();
  expect(writes().at(-1)).toEqual(['/children/child/plans/saved/publish','POST',{expectedRevision:3}]);
});

it('a pending confirmation is cleared when access to the child changes', async () => {
  const w=mountPanel();
  w.vm.publish({...child.plans[0],status:'DRAFT',revision:1});
  expect(w.vm.publishTarget).toBeTruthy();
  await w.setProps({child:{...child,role:'VIEWER'}});
  expect(w.vm.publishTarget).toBeNull();
  await w.vm.confirmPublication();
  expect(request.mock.calls.some(([,method])=>method==='POST')).toBe(false);
});

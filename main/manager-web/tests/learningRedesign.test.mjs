import Vue from 'vue';
import {parseComponent,compile} from 'vue-template-compiler';
import {afterEach,describe,expect,it,vi} from 'vitest';
import homeSource from '../src/components/learning/LearningHome.vue?raw';
import planSource from '../src/components/learning/LearningPlans.vue?raw';
import materialSource from '../src/components/KnowledgeReadingMaterials.vue?raw';

const mounted=[];
function component(source,bindings={}){return new Function(...Object.keys(bindings),parseComponent(source).script.content.replace(/^import .*;$/gm,'').replace('export default','return'))(...Object.values(bindings));}
function mount(type,props={}){const vm=new Vue({...type,propsData:props});vm.$message={success:vi.fn(),error:vi.fn()};mounted.push(vm);return vm;}
function deferred(){let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};}
afterEach(()=>mounted.splice(0).forEach(vm=>{vm.$el?.remove?.();vm.$destroy();}));

describe('learning home presentation',()=>{
  const Home=component(homeSource,{mascot:'robot.png'});
  function renderHome(tasks){
    const compiled=compile(parseComponent(homeSource).template.content);
    const rendered={...Home,render:new Function(compiled.render),staticRenderFns:compiled.staticRenderFns.map(fn=>new Function(fn)),components:{'el-button':{props:['disabled'],render(h){return h('button',{attrs:{disabled:this.disabled},on:this.$listeners},this.$slots.default);}},'el-input':{render:h=>h('input')}}};
    const root=new Vue({render:h=>h(rendered,{props:{canStudy:true,writable:true,workspace:{today:{tasks}}}})}).$mount();document.body.appendChild(root.$el);mounted.push(root);return root.$children[0];
  }
  it.each([2,3])('keeps all %i pending tasks selectable and emits the selected task ID',async count=>{
    const tasks=Array.from({length:count},(_,i)=>({id:'task-'+i,title:'任务 '+i,status:i===0?'ACTIVE':'READY',minutes:4}));
    const vm=renderHome(tasks),start=vi.fn();vm.$on('start',start);
    const details=vm.$el.querySelector('.today-all-tasks');expect(details).not.toBeNull();expect(details.open).toBe(false);details.querySelector('summary').click();
    const actions=details.querySelectorAll('button');expect(actions).toHaveLength(count);actions[count-1].click();await Vue.nextTick();expect(start).toHaveBeenCalledWith('task-'+(count-1));
  });
  it.each([0,1])('renders %i pending task without redundant selectors or fabricated actions',async count=>{
    const vm=renderHome(count?[{id:'only',title:'唯一任务',status:'READY',minutes:4}]:[]),start=vi.fn();vm.$on('start',start);
    expect(vm.$el.querySelector('.today-all-tasks')).toBeNull();vm.$el.querySelector('.today-focus button').click();await Vue.nextTick();expect(start.mock.calls).toEqual(count?[['only']]:[]);
  });
  it('prioritizes an active task and distinguishes completed work from waiting assessments',()=>{
    const vm=mount(Home,{canStudy:true,workspace:{today:{tasks:[{id:'new',status:'READY'},{id:'done',status:'DONE',outcome:'NEEDS_PRACTICE'},{id:'waiting',status:'WAITING'},{id:'active',status:'ACTIVE'},{id:'old',status:'SUPERSEDED'}]}}});
    expect(vm.nextTask.id).toBe('active');expect(vm.completed).toBe(1);expect(vm.tasks).toHaveLength(4);expect(vm.finishedTasks).toHaveLength(2);expect(vm.taskLabel(vm.tasks[1])).toBe('还需练习');
  });
  it('never fabricates progress or a lesson for an empty or historical profile',()=>{
    const vm=mount(Home,{historical:true,workspace:{}});expect(vm.completed).toBe(0);expect(vm.nextTask).toBeUndefined();expect(vm.dueCount).toBe(0);expect(vm.emptyTitle).toContain('回看');
  });
  it('quick search emits the actual submitted word and ignores an empty input',()=>{
    const vm=mount(Home);const lookup=vi.fn();vm.$on('lookup',lookup);vm.query='  ';vm.lookup();expect(lookup).not.toHaveBeenCalled();vm.query=' apple ';vm.lookup();expect(lookup).toHaveBeenCalledWith('apple');
  });
});

describe('complete plan history',()=>{
  it('loads page four from the server and retains its true total',async()=>{
    const request=vi.fn().mockResolvedValue({items:[{id:'31'}],total:43});const vm=mount(component(planSource,{request}),{childId:'first'});vm.page=4;await vm.load();expect(request.mock.calls[0][0]).toContain('page=4&pageSize=10');expect(vm.total).toBe(43);expect(vm.items[0].id).toBe('31');
  });
  it('a slower previous search cannot replace a newer filtered page',async()=>{
    const old=deferred(),latest=deferred(),request=vi.fn().mockReturnValueOnce(old.promise).mockReturnValueOnce(latest.promise);const vm=mount(component(planSource,{request}),{childId:'first'});
    const first=vm.load();vm.appliedQuery='new';const second=vm.load();latest.resolve({items:[{id:'new'}],total:1});await second;old.resolve({items:[{id:'old'}],total:43});await first;expect(vm.items[0].id).toBe('new');expect(vm.total).toBe(1);
  });
  it('closing the plan view discards a pending result',async()=>{
    const pending=deferred(),vm=mount(component(planSource,{request:()=>pending.promise}),{childId:'first'});const work=vm.load();vm.$destroy();pending.resolve({items:[{id:'old'}],total:1});await work;expect(vm.items).toHaveLength(0);
  });
});

describe('embedded reading material management',()=>{
  it('requires an accessible selected child rather than falling back to another child',async()=>{
    const request=vi.fn().mockResolvedValue([{id:'other',grade:3}]);const vm=mount(component(materialSource,{educationRequest:request,importEducationBook:vi.fn()}),{contextChild:'missing',embedded:true});await vm.$options.mounted[0].call(vm);expect(vm.childId).toBe('');expect(request).toHaveBeenCalledTimes(1);
  });
  it('explains missing requirements and rejects oversized or unsupported files',()=>{
    const vm=mount(component(materialSource,{educationRequest:vi.fn(),importEducationBook:vi.fn()}));vm.openCreate();expect(vm.missingFields).toContain('资料标题');expect(vm.missingFields).toContain('阅读授权确认');
    vm.selectFile({target:{files:[{name:'book.pdf',size:100}],value:'x'}});expect(vm.form.file).toBeNull();expect(vm.fileError).toContain('TXT');
    vm.selectFile({target:{files:[{name:'book.epub',size:6*1024*1024}],value:'x'}});expect(vm.form.file).toBeNull();
  });
  it('a delayed preview cannot show a previous child material',async()=>{
    const pending=deferred(),vm=mount(component(materialSource,{educationRequest:()=>pending.promise,importEducationBook:vi.fn()}));vm.childId='first';const work=vm.fetchPreview({id:'old-book'},0);vm.childId='next';vm.scope++;pending.resolve({title:'old-book'});await work;expect(vm.previewVisible).toBe(false);expect(vm.page).toBeNull();
  });
  it('returns to the same embedded bookshelf without a cross-module redirect',()=>{
    const vm=mount(component(materialSource,{educationRequest:vi.fn(),importEducationBook:vi.fn()}),{embedded:true});const shelf=vi.fn();vm.$on('shelf',shelf);vm.goToShelf();expect(shelf).toHaveBeenCalledOnce();
  });
});

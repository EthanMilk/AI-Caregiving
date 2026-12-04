import Vue from 'vue';
import { Drawer } from 'element-ui';
import {parseComponent} from 'vue-template-compiler';
import {afterEach,expect,it} from 'vitest';
import source from '../src/components/AccessibleDrawer.vue?raw';

const script=parseComponent(source).script.content.replace(/^import .*;$/gm,'').replace('export default','return');
const component=new Function('Drawer',script)(Drawer);
let vm;
afterEach(()=>{vm?.$destroy();document.body.innerHTML='';});
it('gives multiple hidden and visible drawers independent accessible titles',async()=>{
  vm=new Vue({data:()=>({answerTitle:'作答详情'}),render(h){return h('div',[
    h(component,{props:{title:'词条详情',visible:false,modal:false}}),
    h(component,{props:{title:this.answerTitle,visible:true,modal:false}})
  ]);}}).$mount();document.body.appendChild(vm.$el);await Vue.nextTick();
  const dialogs=[...vm.$el.querySelectorAll('[role="dialog"]')];expect(dialogs).toHaveLength(2);
  const titles=dialogs.map(d=>document.getElementById(d.getAttribute('aria-labelledby')));
  expect(titles.map(t=>t.textContent)).toEqual(['词条详情','作答详情']);
  expect(titles[0].id).not.toBe(titles[1].id);
  vm.answerTitle='复核作答详情';await Vue.nextTick();expect(titles[1].textContent).toBe('复核作答详情');
  const ids=[...vm.$el.querySelectorAll('[id]')].map(e=>e.id);expect(new Set(ids).size).toBe(ids.length);
});

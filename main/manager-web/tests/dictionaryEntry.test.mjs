import Vue from 'vue';
import {parseComponent} from 'vue-template-compiler';
import {describe,it,expect} from 'vitest';
import source from '../src/components/DictionaryEntry.vue?raw';
import {dictionaryDefinitions} from '../src/utils/dictionaryPresentation.mjs';
const script=parseComponent(source).script.content.replace(/^import .*;$/gm,'').replace('export default','return');
const component=new Function('WordDemonstration','dictionaryDefinitions',script)({},dictionaryDefinitions);
describe('definition-first dictionary entries',()=>{
  it('keeps all source senses while paging and switching between English and Chinese',async()=>{
    const definitions=Array.from({length:14},(_,i)=>({text:'义项 '+i,language:'zh'})).concat([{text:'English sense',language:'en'}]);
    const vm=new Vue({...component,propsData:{entry:{query:'study',language:'en',dictionaryDefinitions:definitions}}});
    expect(vm.view).toBe('meaning');expect(vm.visibleDefinitions.length).toBe(6);vm.definitionPage=3;expect(vm.visibleDefinitions.length).toBe(2);
    vm.definitionLanguage='en';await Vue.nextTick();expect(vm.definitionPage).toBe(1);expect(vm.visibleDefinitions[0].text).toBe('English sense');vm.$destroy();
  });
  it('resets a new word to its definition and does not invent an illustration or phonics',async()=>{
    const vm=new Vue({...component,propsData:{entry:{query:'cat',language:'en',dictionaryDefinitions:[{text:'猫',language:'zh'}]}}});
    vm.view='learning';vm.entry={query:'astronomy',language:'en',dictionaryDefinitions:[{text:'天文学',language:'zh'}]};await Vue.nextTick();expect(vm.view).toBe('meaning');expect(vm.visibleDefinitions[0].text).toBe('天文学');
    expect(vm.safeLink('javascript:alert(1)')).toBe(false);vm.$destroy();
  });
  it('preserves the selected English senses and page when pronunciation credits arrive',async()=>{
    const definitions=[{text:'跑',language:'zh'},...Array.from({length:9},(_,i)=>({text:'sense '+i,language:'en'}))];
    const entry={query:'run',language:'en',dictionaryDefinitions:definitions};
    const vm=new Vue({...component,propsData:{entry}});
    vm.definitionLanguage='en';await Vue.nextTick();
    vm.definitionPage=2;
    vm.entry={...entry,resolvedWordAudioLabel:'美式真人录音',resolvedWordRecording:{locale:'en-US'}};
    await Vue.nextTick();
    expect(vm.definitionLanguage).toBe('en');
    expect(vm.definitionPage).toBe(2);
    expect(vm.visibleDefinitions[0].text).toBe('sense 6');
    vm.$destroy();
  });
  it('retains legacy meanings during a rolling backend update without displaying a missing-value placeholder as a definition',()=>{
    expect(dictionaryDefinitions({meaningZh:'暂无经整理的中文释义'})).toEqual([]);
    expect(dictionaryDefinitions({meaningZh:'猫'})).toEqual([{text:'猫',language:'zh',examples:[]}]);
  });
  it('keeps character glosses out of the definition of an unverified whole term',()=>{
    const characters=[{definitionEn:'sun'},{definitionEn:'moon'}];
    expect(dictionaryDefinitions({query:'日月',characters})).toEqual([]);
    expect(dictionaryDefinitions({query:'日月',characters,dictionaryDefinitions:[]})).toEqual([]);
    expect(dictionaryDefinitions({query:'日',characters:characters.slice(0,1)})).toHaveLength(1);
  });
});

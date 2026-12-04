import { dictionaryContent } from '../src/utils/dictionaryPresentation.mjs';
import Vue from 'vue';
import {parseComponent} from 'vue-template-compiler';
import {afterEach,describe,expect,it,vi} from 'vitest';
import {englishFrame} from '../src/utils/englishLearning.mjs';
import source from '../src/components/LearningWordCard.vue?raw';

const script=parseComponent(source).script.content.replace(/^import .*;$/gm,'').replace('export default','return');
const component=new Function('englishFrame','dictionaryContent',script)(englishFrame,dictionaryContent);
let vm;
function screen(entry,active){
  vi.useFakeTimers();vm=new Vue({...component,propsData:{entry,active}});return vm;
}
afterEach(()=>{vm?.$destroy();vi.useRealTimers();});

describe('dictionary card visibility',()=>{
  it('does not run the English animation while its tab is hidden',async()=>{
    const c=screen({query:'ship',language:'en',graphemes:['sh','i','p']},false);
    c.replay();expect(vi.getTimerCount()).toBe(0);
    c.active=true;await Vue.nextTick();expect(vi.getTimerCount()).toBe(1);
    vi.advanceTimersByTime(450);const position=c.englishElapsed;
    c.active=false;await Vue.nextTick();vi.advanceTimersByTime(10000);
    expect(vi.getTimerCount()).toBe(0);expect(c.englishElapsed).toBe(position);
  });
  it('does not retain a Chinese stroke timer after hiding or destruction',async()=>{
    const c=screen({query:'明',language:'zh',characters:[{strokes:['one','two']}]},true);
    c.replay();expect(vi.getTimerCount()).toBe(1);
    vi.advanceTimersByTime(600);expect(c.strokeIndex).toBe(1);
    c.active=false;await Vue.nextTick();vi.advanceTimersByTime(3000);
    expect(c.strokeIndex).toBe(1);expect(vi.getTimerCount()).toBe(0);
    c.active=true;await Vue.nextTick();expect(vi.getTimerCount()).toBe(1);
    c.$destroy();expect(vi.getTimerCount()).toBe(0);
  });
});

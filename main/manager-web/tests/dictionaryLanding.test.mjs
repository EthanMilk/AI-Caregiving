import Vue from 'vue';
import {parseComponent} from 'vue-template-compiler';
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest';
import source from '../src/views/LearningManagement.vue?raw';
import {dictionaryInteraction} from '../src/utils/dictionaryInteraction.mjs';
import {mallShelfLocation,mallShelfSelection} from '../src/utils/mallShelfRoute.mjs';
import {requestedContext,rememberContext,resolveFamilyContext} from '../src/utils/associationContext.mjs';
import {requestedAgeStage,rememberAgeStage,ageStagePath} from '../src/utils/ageStages.mjs';
import {needsChildSelection} from '../src/utils/workspacePresentation.mjs';
import {dictionaryExamples} from '../src/utils/dictionaryPresentation.mjs';
const request=vi.fn(),bindings={HeaderBar:{},FamilyMallPoints:{},AccessibleDrawer:{},LearningWordCard:{},DictionaryBooks:{},DictionaryActivity:{},ReadingExplanation:{},OfflineLearningPanel:{},LearningJourney:{},LearningHome:{},LearningPlans:{},KnowledgeReadingMaterials:{},EducationCourseEditor:{},AgeStagePanel:{},WorkspaceDevicePicker:{},requestedContext,rememberContext,resolveFamilyContext,requestedAgeStage,rememberAgeStage,ageStagePath,needsChildSelection,dictionaryExamples,dictionaryInteraction,mallShelfLocation,mallShelfSelection,request,monitorRequest:request,api:{},importEducationBook:vi.fn()};
const script=parseComponent(source).script.content.replace(/^import .*;$/gm,'').replace('export default','return');
const component=new Function(...Object.keys(bindings),script)(...Object.values(bindings));
const ming={query:'明',language:'zh',characters:[{character:'明',strokes:['stroke'],pinyinDiagram:{syllable:'míng'}}]};
let vm;
function deferred(){let resolve,reject;return {promise:new Promise((done,fail)=>{resolve=done;reject=fail;}),resolve,reject};}
beforeEach(()=>{request.mockReset();vm=new Vue(component);vm.tab='dictionary';vm.$message={error:vi.fn(),info:vi.fn()};});
afterEach(()=>vm.$destroy());
describe('dictionary landing and requests',()=>{
  it('opens at search without silently fetching a sample or playing audio',async()=>{
    request.mockResolvedValue(ming);await vm.ensureDictionaryExample();expect(vm.entry).toBe(null);expect(vm.dictionaryStatus).toBe('idle');expect(vm.audioUrl).toBe('');expect(request).not.toHaveBeenCalled();
  });
  it('does not replace input already typed while the workspace initializes',async()=>{
    vm.query='ship';await vm.ensureDictionaryExample();expect(request).not.toHaveBeenCalled();expect(vm.query).toBe('ship');
  });
  it('has a distinct loading state and renders the returned card',async()=>{
    const pending=deferred();request.mockReturnValue(pending.promise);vm.query='明';const operation=vm.lookup();expect(vm.dictionaryStatus).toBe('loading');await Promise.resolve();pending.resolve(ming);await operation;expect(vm.dictionaryStatus).toBe('success');expect(vm.entry.query).toBe('明');
  });
  it('retains a visible failure message and retries the same word',async()=>{
    request.mockRejectedValueOnce(new Error('网络暂不可用')).mockResolvedValueOnce(ming);vm.query='明';await vm.lookup();expect(vm.dictionaryStatus).toBe('error');expect(vm.dictionaryMessage).toBe('网络暂不可用');expect(vm.entry).toBe(null);await vm.retryDictionary();expect(vm.dictionaryStatus).toBe('success');expect(request).toHaveBeenCalledTimes(2);
  });
  it('distinguishes no result from a failed connection',async()=>{
    vm.query='测试';request.mockResolvedValue(null);await vm.lookup();expect(vm.dictionaryStatus).toBe('empty');expect(vm.dictionaryMessage).toContain('未找到');
    request.mockRejectedValue(new Error('暂未收录这个词条'));await vm.lookup();expect(vm.dictionaryStatus).toBe('empty');
  });
  it('does not show an obsolete error after the user enters another query',async()=>{
    const pending=deferred();request.mockReturnValue(pending.promise);vm.query='cat';const operation=vm.lookup();await Promise.resolve();vm.query='ship';vm.dictionaryInputChanged();pending.reject(new Error('旧查询错误'));await operation;expect(vm.dictionaryStatus).toBe('idle');expect(vm.dictionaryMessage).toBe('');expect(vm.entry).toBe(null);
  });
  it('does not restore the default card after leaving the page',async()=>{
    const pending=deferred();request.mockReturnValue(pending.promise);vm.query='明';const operation=vm.lookup();await Promise.resolve();vm.$destroy();pending.resolve(ming);await operation;expect(vm.entry).toBe(null);expect(vm.audioUrl).toBe('');
  });
  it('pinyin candidates open the selected Hanzi and never reinterpret it as an English word',async()=>{
    vm.dictionaryLanguage='zh';vm.query='ming';request.mockResolvedValueOnce({items:[{word:'明',pinyin:['míng']}],page:1,hasMore:false}).mockResolvedValueOnce(ming);
    await vm.lookup();expect(vm.dictionaryStatus).toBe('candidates');expect(request.mock.calls[0][0]).toContain('/dictionary/search?query=ming&language=zh');
    await vm.chooseDictionaryCandidate('明');expect(vm.entry.query).toBe('明');expect(vm.dictionaryStatus).toBe('success');
  });
  it('prefix browsing is paginated and switching input invalidates stale candidates',async()=>{
    const pending=deferred();request.mockReturnValue(pending.promise);vm.query='ap*';const operation=vm.lookup(false,2);await Promise.resolve();expect(request.mock.calls[0][0]).toBe('/dictionary/search?query=ap&language=en&page=2');
    vm.query='ship';vm.dictionaryInputChanged();pending.resolve({items:[{word:'apple'}],page:2,hasMore:true});await operation;expect(vm.dictionaryCandidates).toEqual([]);expect(vm.dictionaryStatus).toBe('idle');
  });
  it('unavailable upstream data can be retried but a confirmed missing word is empty',async()=>{
    vm.query='unlisted';request.mockResolvedValueOnce({query:'unlisted',dictionaryStatus:'UNAVAILABLE',dictionaryNotice:'来源暂不可达'}).mockResolvedValueOnce({query:'unlisted',dictionaryStatus:'NOT_FOUND',dictionaryNotice:'来源尚未收录'});
    await vm.lookup();expect(vm.dictionaryStatus).toBe('error');await vm.retryDictionary();expect(vm.dictionaryStatus).toBe('empty');expect(vm.entry).toBe(null);
  });
  it('keeps the selected dictionary label consistent when the actual query changes language',async()=>{
    vm.dictionaryLanguage='en';vm.query='明';request.mockResolvedValue(ming);await vm.lookup();expect(vm.dictionaryLanguage).toBe('zh');expect(vm.entry.query).toBe('明');
  });
});

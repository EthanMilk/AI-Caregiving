import Vue from 'vue';
import {parseComponent} from 'vue-template-compiler';
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest';
import source from '../src/components/DictionaryBooks.vue?raw';
const request=vi.fn();
const component=new Function('DictionaryEntry','request','AccessibleDrawer',parseComponent(source).script.content.replace(/^import .*;$/gm,'').replace('export default','return'))({},request,{});
const books=['hanzi','words','english'].map(id=>({id,title:id,ready:true,total:105,initials:['A','M'],revision:'v1'}));
let vm;
function deferred(){let resolve,reject;return {promise:new Promise((yes,no)=>{resolve=yes;reject=no;}),resolve,reject};}
beforeEach(()=>{request.mockReset();vm=new Vue({...component,propsData:{active:true,status:'idle',contextKey:'child:current'}});vm.$el={querySelector:()=>null};});
afterEach(()=>{vm.$destroy();vi.useRealTimers();});
describe('book dictionary navigation and explicit offline saving',()=>{
  it('loads only directory metadata on the shelf and opens a complete paged directory',async()=>{
    request.mockResolvedValueOnce({books,radicals:['氵']});await vm.loadBooks();expect(vm.books).toHaveLength(3);expect(request.mock.calls).toEqual([['/dictionary/books']]);
    request.mockResolvedValueOnce({items:[{word:'明'}],total:105,page:1});vm.openBook('hanzi');await Vue.nextTick();await Promise.resolve();expect(vm.items[0].word).toBe('明');expect(request.mock.calls[1][0]).toContain('/dictionary/books/hanzi/entries?');expect(request.mock.calls.some(call=>call[0].startsWith('/dictionary?'))).toBe(false);
  });
  it('ignores old book replies and keeps filters and page when a detail closes',async()=>{
    vm.books=books;const old=deferred();request.mockReturnValueOnce(old.promise).mockResolvedValueOnce({items:[{word:'banana'}],total:100,page:3});vm.openBook('hanzi');vm.openBook('english');vm.page=3;vm.applied.query='ba';vm.filter.query='ba';
    await Promise.resolve();old.resolve({items:[{word:'旧'}],total:1,page:1});await Vue.nextTick();await Promise.resolve();expect(vm.items[0].word).toBe('banana');
    const emitted=[];vm.$on('lookup',word=>emitted.push(word));vm.openEntry('banana');vm.closeDetail();expect(emitted).toEqual(['banana']);expect(vm.bookId).toBe('english');expect(vm.page).toBe(3);expect(vm.applied.query).toBe('ba');
  });
  it('uses submitted filters for the saved range and requests a preview before any download',async()=>{
    vm.bookId='hanzi';vm.applied={query:'ming',initial:'M',radical:'日',strokes:8};vm.filter.query='unsent';vm.page=2;vm.pageSize=50;vm.offlineVisible=true;
    request.mockResolvedValueOnce({count:50,available:40,needed:10,revision:'v1',pool:{bytes:0,limitBytes:64000000}});await vm.loadPreview();expect(request.mock.calls[0][1]).toBe('POST');expect(request.mock.calls[0][2]).toEqual({book:'hanzi',query:'ming',initial:'M',radical:'日',strokes:8,page:2,pageSize:50,limit:20});expect(request.mock.calls).toHaveLength(1);
  });
  it('never lets a late preview replace a newer save range',async()=>{
    vm.offlineVisible=true;const first=deferred();request.mockReturnValueOnce(first.promise).mockResolvedValueOnce({count:100});const old=vm.loadPreview();vm.saveLimit=100;await vm.loadPreview();first.resolve({count:20});await old;expect(vm.preview.count).toBe(100);
  });
  it('stops task polling on close and does not restart it from a late response',async()=>{
    vi.useFakeTimers();vm.offlineVisible=true;const pending=deferred();request.mockReturnValueOnce(pending.promise);const polling=vm.loadJobs();vm.closeOffline();pending.resolve([{status:'RUNNING'}]);await polling;await vi.advanceTimersByTimeAsync(10000);expect(request.mock.calls).toHaveLength(1);expect(vm.jobs).toEqual([]);expect(vm.pollTimer).toBeNull();
  });
  it('uses the server preview revision and does not allow a second active task',async()=>{
    vm.offlineVisible=true;vm.bookId='words';vm.preview={count:20,revision:'reviewed-v1'};request.mockResolvedValueOnce({id:'job'}).mockResolvedValueOnce([{status:'RUNNING'}]).mockResolvedValueOnce({count:20,revision:'reviewed-v1'});await vm.startSave();expect(request.mock.calls[0][2].revision).toBe('reviewed-v1');const count=request.mock.calls.length;await vm.startSave();expect(request.mock.calls).toHaveLength(count);
  });
  it('closes the old entry and stops its audio when the child context or active tab changes',async()=>{
    let clears=0;vm.$on('clear',()=>clears++);vm.openEntry('明');vm.contextKey='other:current';await Vue.nextTick();expect(vm.detailVisible).toBe(false);expect(clears).toBe(1);vm.openEntry('ship');vm.active=false;await Vue.nextTick();expect(vm.detailVisible).toBe(false);expect(clears).toBe(2);
  });
  it('does not surface a different word while its detail is being loaded',()=>{
    vm.selectedWord='dog';vm.entry={query:'cat'};expect(vm.matchingEntry).toBe(false);vm.entry={query:'dog'};expect(vm.matchingEntry).toBe(true);expect(vm.failedResults({results:{dog:{state:'SAVED'},cat:{state:'FAILED',reason:'network'}}})).toEqual({cat:{state:'FAILED',reason:'network'}});
  });
  it('normalizes numeric strings from the platform API before checking zero remaining downloads',async()=>{
    vm.offlineVisible=true;request.mockResolvedValueOnce({count:20,available:'20',needed:'0',estimatedBytes:'0'});await vm.loadPreview();expect(vm.preview.needed).toBe(0);expect(vm.preview.available).toBe(20);
    request.mockResolvedValueOnce([{status:'COMPLETED',total:20,processed:20,saved:'0',reused:'20',failed:'0'}]);await vm.loadJobs();expect(vm.jobs[0].failed).toBe(0);expect(vm.jobs[0].reused).toBe(20);
  });
});

import Vue from 'vue';
import { parseComponent } from 'vue-template-compiler';
import { afterEach, expect, it, vi } from 'vitest';
import source from '../src/components/PetGrowthPanel.vue?raw';
const request=vi.fn();
const script=parseComponent(source).script.content.replace(/^import .*;$/gm,'').replace('export default','return');
const component=new Function('request',script)(request);let screen;
function mount(){screen=new Vue({...component,propsData:{childId:'first',writable:true}});screen.$message={error:vi.fn()};return screen;}
function deferred(){let resolve,reject;return {promise:new Promise((yes,no)=>{resolve=yes;reject=no;}),resolve,reject};}
afterEach(()=>{screen?.$destroy();request.mockReset();});
it('clears previous child information immediately even if the next load fails',async()=>{
 request.mockResolvedValueOnce({memory:[{id:'first-record'}],followups:[]});const vm=mount();await vi.waitFor(()=>expect(vm.rows.length).toBe(1));
 request.mockRejectedValueOnce(new Error('network offline'));vm.childId='second';await Vue.nextTick();
 expect(vm.rows).toEqual([]);expect(vm.form).toEqual({});await vi.waitFor(()=>expect(vm.loading).toBe(false));
});
it('does not let an old load overwrite the selected child after reconnect',async()=>{
 const old=deferred();request.mockReturnValueOnce(old.promise).mockResolvedValueOnce({memory:[{id:'second-record'}],followups:[]});
 const vm=mount();vm.childId='second';await Vue.nextTick();await vi.waitFor(()=>expect(vm.rows[0]?.id).toBe('second-record'));
 old.resolve({memory:[{id:'first-record'}],followups:[]});await Promise.resolve();expect(vm.rows[0].id).toBe('second-record');
});
it('retains the same creation identifier across a failed save and retry',async()=>{
 request.mockResolvedValue({memory:[],followups:[],revision:12,memoryEpoch:'7'});const vm=mount();await vi.waitFor(()=>expect(vm.loading).toBe(false));
 vm.create();vm.form.content='学会了画画';const id=vm.form.creationId;
 request.mockRejectedValueOnce(new Error('connection lost'));await vm.save();expect(vm.form.creationId).toBe(id);expect(vm.editing).toBe(true);
 request.mockResolvedValue({memory:[],followups:[],revision:13,memoryEpoch:'8'});await vm.load();await vm.save();
 const writes=request.mock.calls.filter(args=>args[1]==='POST');expect(writes).toHaveLength(2);expect(writes[0][2].creationId).toBe(writes[1][2].creationId);
 expect(writes[1][2].baseRevision).toBe(12);expect(writes[1][2].baseMemoryEpoch).toBe('7');
});
it('deletes exactly the version that the parent reviewed',async()=>{
 request.mockResolvedValue({memory:[],followups:[]});const vm=mount();await vi.waitFor(()=>expect(vm.loading).toBe(false));vm.$confirm=()=>Promise.resolve();
 await vm.remove({id:'record',revision:3});expect(request).toHaveBeenCalledWith('/children/first/growth/memory/record?revision=3','DELETE');
});

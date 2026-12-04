import Vue from 'vue';
import { parseComponent } from 'vue-template-compiler';
import { afterEach, expect, it, vi } from 'vitest';
import source from '../src/components/OfflineLearningPanel.vue?raw';

const request=vi.fn(),savePack=vi.fn(),savedPack=vi.fn(),acknowledgePack=vi.fn(),removePack=vi.fn();
const script=parseComponent(source).script.content.replace(/^import .*;$/gm,'').replace('export default','return');
const component=new Function('request','savePack','savedPack','acknowledgePack','removePack',script)(request,savePack,savedPack,acknowledgePack,removePack);
const pack={scope:'account-child-one',grant:'issued-grant',grade:3,expiresAt:Date.now()+3600000};
let screen;
function mount(){screen=new Vue({...component,propsData:{childId:'child-one'}});return screen;}
function deferred(){let resolve;return {promise:new Promise(done=>resolve=done),resolve};}
afterEach(()=>{screen?.$destroy();[request,savePack,savedPack,acknowledgePack,removePack].forEach(mock=>mock.mockReset());vi.unstubAllGlobals();});

it('restores the authenticated child pack without extending its expiry or losing pending records',async()=>{
 request.mockResolvedValue(pack);savedPack.mockResolvedValue({pack,pending:[{id:'event'}]});
 const vm=mount();await vi.waitFor(()=>expect(vm.scope).toBe(pack.scope));
 expect(vm.expired).toBe(false);expect(vm.message).toContain('1 条');expect(savePack).not.toHaveBeenCalled();
});
it('retains sync and clear access for expired packs while disabling reading',async()=>{
 request.mockResolvedValue(pack);savedPack.mockResolvedValue({pack:{...pack,expiresAt:Date.now()-1},pending:[]});
 const vm=mount();await vi.waitFor(()=>expect(vm.scope).toBe(pack.scope));
 expect(vm.expired).toBe(true);expect(vm.message).toContain('先同步');
 const open=vi.spyOn(window,'open').mockImplementation(()=>{});vm.open();expect(open).not.toHaveBeenCalled();open.mockRestore();
});
it('does not reopen an old or erased grant and sends the saved grant when syncing old grade records',async()=>{
 request.mockResolvedValue(pack);const old={pack:{...pack,grant:'old-grant'},pending:[{id:'old-event'}]};savedPack.mockResolvedValue(old);
 const vm=mount();await vi.waitFor(()=>expect(vm.scope).toBe(pack.scope));expect(vm.expired).toBe(true);
 request.mockResolvedValue({accepted:['old-event']});await vm.sync();
 expect(request).toHaveBeenCalledWith('/children/child-one/offline/sync','POST',expect.objectContaining({grant:'old-grant'}));
});
it('does not expose a previous child pack after switching profiles during restore',async()=>{
 const delayed=deferred();request.mockReturnValueOnce(delayed.promise).mockRejectedValue(new Error('no permission'));
 const vm=mount();vm.childId='child-two';await Vue.nextTick();delayed.resolve(pack);
 await Promise.resolve();await Promise.resolve();expect(vm.scope).toBe('');expect(savedPack).not.toHaveBeenCalled();
});
it('does not select the previous child after a slow local save completes',async()=>{
 request.mockRejectedValueOnce(new Error('no cached pack'));
 const vm=mount();await Promise.resolve();const delayed=deferred();
 request.mockResolvedValue(pack);savePack.mockReturnValueOnce(delayed.promise);
 vi.stubGlobal('navigator',{serviceWorker:{register:vi.fn().mockResolvedValue({active:{state:'activated'}})}});
 const operation=vm.download();await vi.waitFor(()=>expect(savePack).toHaveBeenCalled());
 request.mockRejectedValue(new Error('unavailable'));vm.childId='child-two';await Vue.nextTick();
 delayed.resolve();await operation;expect(vm.scope).toBe('');expect(vm.message).toBe('');
});
it('does not clear another profile after a delayed confirmation',async()=>{
 request.mockRejectedValue(new Error('unavailable'));const vm=mount(),confirmation=deferred();vm.scope=pack.scope;
 vm.$confirm=()=>confirmation.promise;const operation=vm.clear();vm.childId='child-two';await Vue.nextTick();
 confirmation.resolve();await operation;expect(removePack).not.toHaveBeenCalled();
});

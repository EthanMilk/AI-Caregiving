import Vue from 'vue';
import { parseComponent } from 'vue-template-compiler';
import { afterEach, expect, it, vi } from 'vitest';
import source from '../src/components/CameraPreview.vue?raw';
const script=parseComponent(source).script.content.replace(/^import .*;$/gm,'').replace(/function request\(mac,path,method\)\{[\s\S]*?\n\}/,'').replace('export default','return');
const request=vi.fn(),saveCameraPhoto=vi.fn(),component=new Function('request','saveCameraPhoto',script)(request,saveCameraPhoto);
let screen;
function mount(){vi.useFakeTimers();screen=new Vue({...component,propsData:{mac:'device-one',active:true}});return screen;}
function deferred(){let resolve;return {promise:new Promise(done=>resolve=done),resolve};}
afterEach(()=>{screen?.$destroy();request.mockReset();saveCameraPhoto.mockReset();vi.useRealTimers();});
it('keeps a single frame in flight and stops a closed preview',async()=>{
 const vm=mount(),frame=deferred();request.mockResolvedValueOnce({id:'lease',expiresAt:Date.now()+100000,intervalMs:1200}).mockReturnValueOnce(frame.promise).mockResolvedValue({});
 await vm.start();expect(request).toHaveBeenCalledTimes(2);vm.stop();frame.resolve({image:'data:image/jpeg;base64,late'});await Promise.resolve();expect(vm.image).toBe('');expect(vm.timer).toBe(null);
});
it('releases the old device lease when switching devices',async()=>{
 const vm=mount(),frame=deferred();request.mockResolvedValueOnce({id:'lease',expiresAt:Date.now()+100000,intervalMs:1200}).mockReturnValueOnce(frame.promise).mockResolvedValue({});
 await vm.start();vm.mac='device-two';await Vue.nextTick();expect(request).toHaveBeenCalledWith('device-one','/lease','DELETE');frame.resolve({image:'late'});await Promise.resolve();expect(vm.image).toBe('');
});
it('does not retain the last frame after a permission or network failure',async()=>{
 const vm=mount();request.mockResolvedValueOnce({id:'lease',expiresAt:Date.now()+100000,intervalMs:1200}).mockRejectedValueOnce(new Error('permission revoked')).mockResolvedValue({});
 await vm.start();await vi.waitFor(()=>expect(vm.session).toBe(null));expect(vm.image).toBe('');expect(vm.error).toContain('permission');
});
it('expires independently of a stalled frame and discards the late result',async()=>{
 const vm=mount(),frame=deferred();request.mockResolvedValueOnce({id:'lease',expiresAt:Date.now()+1000,intervalMs:1200}).mockReturnValueOnce(frame.promise).mockResolvedValue({});
 await vm.start();await vi.advanceTimersByTimeAsync(1001);expect(vm.session).toBe(null);expect(vm.expiryTimer).toBe(null);
 frame.resolve({image:'late'});await Promise.resolve();expect(vm.image).toBe('');expect(vi.getTimerCount()).toBe(0);
});
it('captures with current permission instead of downloading the cached frame',async()=>{
 const vm=mount(),fresh={image:'fresh-jpeg',capturedAt:Date.now()};
 request.mockResolvedValueOnce({id:'lease',expiresAt:Date.now()+100000,intervalMs:1200}).mockResolvedValueOnce({image:'cached'}).mockResolvedValueOnce(fresh).mockResolvedValue({});
 await vm.start();await vi.advanceTimersByTimeAsync(0);expect(vm.image).toBe('cached');
 const saving=vm.savePhoto();expect(saveCameraPhoto).not.toHaveBeenCalled();
 await vi.advanceTimersByTimeAsync(1200);await saving;
 expect(request).toHaveBeenNthCalledWith(3,'device-one','/lease/frame','POST');
 expect(saveCameraPhoto).toHaveBeenCalledOnce();expect(saveCameraPhoto).toHaveBeenCalledWith(fresh.image,fresh.capturedAt);
 expect(vm.image).toBe(fresh.image);expect(vm.saving).toBe(false);
});
it('does not save a late photo after stop or a device switch',async()=>{
 const vm=mount(),fresh=deferred();
 request.mockResolvedValueOnce({id:'lease',expiresAt:Date.now()+100000,intervalMs:1200}).mockResolvedValueOnce({image:'cached'}).mockReturnValueOnce(fresh.promise).mockResolvedValue({});
 await vm.start();await vi.advanceTimersByTimeAsync(0);expect(vm.image).toBe('cached');vm.nextCaptureAt=0;
 const saving=vm.savePhoto();expect(request).toHaveBeenNthCalledWith(3,'device-one','/lease/frame','POST');vm.stop();fresh.resolve({image:'fresh-jpeg',capturedAt:Date.now()});await saving;
 expect(saveCameraPhoto).not.toHaveBeenCalled();expect(vm.image).toBe('');expect(vm.timer).toBe(null);
});
it('rejects a revoked photo capture and clears the earlier frame',async()=>{
 const vm=mount();request.mockResolvedValueOnce({id:'lease',expiresAt:Date.now()+100000,intervalMs:1200}).mockResolvedValueOnce({image:'cached'}).mockRejectedValueOnce(new Error('permission revoked')).mockResolvedValue({});
 await vm.start();await vi.advanceTimersByTimeAsync(0);expect(vm.image).toBe('cached');vm.nextCaptureAt=0;await vm.savePhoto();
 expect(saveCameraPhoto).not.toHaveBeenCalled();expect(vm.image).toBe('');expect(vm.session).toBe(null);expect(vm.error).toContain('permission');
});
it('waits for the asynchronous S31 capture without running a second preview loop',async()=>{
 const vm=mount(),fresh={image:'fresh-jpeg',capturedAt:Date.now()};
 request.mockResolvedValueOnce({id:'lease',expiresAt:Date.now()+100000,intervalMs:1200}).mockResolvedValueOnce({image:'cached'}).mockResolvedValueOnce({waiting:true}).mockResolvedValueOnce(fresh).mockResolvedValue({});
 await vm.start();await vi.advanceTimersByTimeAsync(0);vm.nextCaptureAt=0;
 const saving=vm.savePhoto();await vi.advanceTimersByTimeAsync(0);
 expect(vm.saving).toBe(true);expect(vm.session).not.toBe(null);expect(vm.timer).toBe(null);expect(saveCameraPhoto).not.toHaveBeenCalled();
 await vi.advanceTimersByTimeAsync(1200);await saving;
 expect(saveCameraPhoto).toHaveBeenCalledWith(fresh.image,fresh.capturedAt);expect(request.mock.calls.filter(call=>call[1]==='/lease/frame')).toHaveLength(3);
});
it('bounds an unavailable camera and cannot save after stopping during its wait',async()=>{
 const vm=mount();request.mockResolvedValueOnce({id:'lease',expiresAt:Date.now()+100000,intervalMs:1200}).mockResolvedValueOnce({image:'cached'}).mockResolvedValue({waiting:true});
 await vm.start();await vi.advanceTimersByTimeAsync(0);vm.nextCaptureAt=0;
 const saving=vm.savePhoto();await vi.advanceTimersByTimeAsync(16000);await saving;
 expect(vm.session).toBe(null);expect(vm.saving).toBe(false);expect(saveCameraPhoto).not.toHaveBeenCalled();expect(vm.error).toContain('等待已结束');
});

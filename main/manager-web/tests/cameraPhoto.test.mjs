import { afterEach, expect, it, vi } from 'vitest';
import { saveCameraPhoto } from '../src/utils/cameraPhoto.mjs';
afterEach(()=>{vi.restoreAllMocks();vi.unstubAllGlobals();vi.useRealTimers();});
function setup(){
 vi.useFakeTimers();
 const createObjectURL=vi.fn(()=> 'blob:test'),revokeObjectURL=vi.fn();
 vi.stubGlobal('URL',{createObjectURL,revokeObjectURL});
 const click=vi.spyOn(HTMLAnchorElement.prototype,'click').mockImplementation(()=>{});
 return {createObjectURL,revokeObjectURL,click};
}
it('downloads a bounded JPEG locally and revokes its temporary URL',async()=>{
 const mocks=setup();saveCameraPhoto('data:image/jpeg;base64,/9j/2Q==',Date.now());
 expect(mocks.createObjectURL.mock.calls[0][0].type).toBe('image/jpeg');
 expect(mocks.click).toHaveBeenCalledOnce();expect(document.querySelector('a[download]')).toBe(null);
 await vi.advanceTimersByTimeAsync(1000);expect(mocks.revokeObjectURL).toHaveBeenCalledWith('blob:test');
});
it('rejects non-JPEG, malformed, oversized and expired images before downloading',()=>{
 const mocks=setup();
 for(const image of ['https://other/image.jpg','data:image/svg+xml;base64,abcd','data:image/jpeg;base64,@@@@','data:image/jpeg;base64,YWJjZA==','data:image/jpeg;base64,'+'A'.repeat(131073)])
  expect(()=>saveCameraPhoto(image,Date.now())).toThrow();
 expect(()=>saveCameraPhoto('data:image/jpeg;base64,/9j/2Q==',Date.now()-120001)).toThrow();
 expect(mocks.createObjectURL).not.toHaveBeenCalled();expect(mocks.click).not.toHaveBeenCalled();
});

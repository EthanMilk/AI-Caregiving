import { expect, it, vi } from 'vitest';
import source from '../src/apis/httpRequest.js?raw';
const start=source.indexOf('function sendRequest()');
const sendSource=source.slice(start,source.indexOf('\n/**',start));
it('settles requests when silent token refresh fails instead of keeping feature panels busy',async()=>{
 const fly={request:vi.fn()},network=vi.fn();
 const send=new Function('fly','store','i18n','isNotNull','shouldRefresh','triggerSilentRefresh','httpHandlerError','return ('+sendSource+')')
  (fly,{getters:{}},{locale:'zh_CN'},()=>false,()=>true,()=>Promise.reject(new Error('expired session')),vi.fn());
 send().url('/camera/preview').networkFail(network).send();
 await vi.waitFor(()=>expect(network).toHaveBeenCalledOnce());expect(fly.request).not.toHaveBeenCalled();
});
it('an explicit 401 also releases the caller after navigating to login',()=>{
 const begin=source.indexOf('function httpHandlerError('),code=source.slice(begin,source.indexOf('\nlet requestTime',begin));
 const store={commit:vi.fn()},navigate=vi.fn(),fail=vi.fn();
 const handler=new Function('store','goToPage','Constant','showDanger','return ('+code+')')(store,navigate,{PAGE:{LOGIN:'login'}},vi.fn());
 const response={status:200,data:{code:401}};expect(handler(response,fail)).toBe(true);expect(fail).toHaveBeenCalledWith(response);expect(navigate).toHaveBeenCalledWith('login',true);
});

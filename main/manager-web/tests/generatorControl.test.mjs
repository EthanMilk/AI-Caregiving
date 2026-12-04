import {afterEach,describe,expect,it,vi} from 'vitest';
import {startDevicePolling,stopDevicePolling} from '../public/generator/assets/device-control-poll.js';

afterEach(()=>vi.useRealTimers());
describe('theme editor connection refresh',()=>{
  it('refreshes hardware after reconnect, avoids overlapping checks and cleans up',async()=>{
    vi.useFakeTimers();
    let busy=false,offline=true;
    const check=vi.fn();
    startDevicePolling(check,()=>busy,()=>offline);
    startDevicePolling(check,()=>busy,()=>offline);
    await vi.advanceTimersByTimeAsync(5000);expect(check).toHaveBeenCalledTimes(1);expect(check).toHaveBeenLastCalledWith(true);
    offline=false;busy=true;await vi.advanceTimersByTimeAsync(5000);expect(check).toHaveBeenCalledTimes(1);
    busy=false;await vi.advanceTimersByTimeAsync(5000);expect(check).toHaveBeenLastCalledWith(false);
    stopDevicePolling(check);await vi.advanceTimersByTimeAsync(10000);expect(check).toHaveBeenCalledTimes(2);
  });
});

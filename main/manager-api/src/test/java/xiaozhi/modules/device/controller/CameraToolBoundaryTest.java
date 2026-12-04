package xiaozhi.modules.device.controller;

import java.util.Map;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import xiaozhi.common.redis.RedisUtils;
import xiaozhi.modules.device.dto.DeviceToolsCallReqDTO;
import xiaozhi.modules.device.service.DeviceAddressBookService;
import xiaozhi.modules.device.service.DeviceService;
import xiaozhi.modules.sys.service.SysParamsService;

class CameraToolBoundaryTest {
    @Test void genericConsoleCannotBypassCameraConsentAndPreviewLease() {
        DeviceService devices=mock(DeviceService.class);
        var controller=new DeviceController(devices,mock(DeviceAddressBookService.class),mock(RedisUtils.class),mock(SysParamsService.class));
        for (String name : new String[]{"self.camera.preview_frame","self.camera.take_photo","self.camera.capture_preview","self.camera.open_preview","self.camera.renew_live_preview","self.camera.future_capture"}) {
            var request=new DeviceToolsCallReqDTO();request.setName(name);request.setArguments(Map.of());
            assertThrows(RuntimeException.class,()->controller.callDeviceTool("device",request));
        }
        verifyNoInteractions(devices);
    }
    @Test void stoppingAndReadingStatusRemainAvailable() {
        DeviceService devices=mock(DeviceService.class);
        var controller=new DeviceController(devices,mock(DeviceAddressBookService.class),mock(RedisUtils.class),mock(SysParamsService.class));
        for(String name:new String[]{"self.camera.stop_live_preview","self.camera.get_status","self.camera.get_preview_status","self.audio_speaker.set_volume"}) {
            when(devices.callDeviceTool("device",name,Map.of())).thenReturn(Boolean.TRUE);
            var request=new DeviceToolsCallReqDTO();request.setName(name);request.setArguments(Map.of());
            assertEquals(0,controller.callDeviceTool("device",request).getCode());
            verify(devices).callDeviceTool("device",name,Map.of());
        }
    }
}

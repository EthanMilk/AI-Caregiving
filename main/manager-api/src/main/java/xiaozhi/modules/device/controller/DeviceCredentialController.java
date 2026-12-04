package xiaozhi.modules.device.controller;

import java.util.Map;
import lombok.RequiredArgsConstructor;
import org.springframework.web.bind.annotation.*;
import xiaozhi.common.exception.RenException;
import xiaozhi.common.utils.Result;
import xiaozhi.modules.device.service.DeviceAuthService;
import xiaozhi.modules.device.service.DeviceService;

@RestController
@RequestMapping("/device")
@RequiredArgsConstructor
public class DeviceCredentialController {
    private final DeviceService devices;
    private final DeviceAuthService auth;

    @PostMapping("/{mac}/credential")
    public Result<Map<String,String>> provision(@PathVariable String mac) {
        var device=devices.getOwnedDeviceByMacAddress(mac);
        if (device==null) throw new RenException("设备不存在或无权访问");
        return new Result<Map<String,String>>().ok(auth.provision(mac,device.getId()));
    }
}

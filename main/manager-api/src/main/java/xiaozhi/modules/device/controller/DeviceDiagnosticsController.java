package xiaozhi.modules.device.controller;

import jakarta.servlet.http.HttpServletResponse;
import lombok.RequiredArgsConstructor;
import org.apache.shiro.authz.annotation.RequiresPermissions;
import org.springframework.web.bind.annotation.*;
import xiaozhi.common.utils.Result;
import xiaozhi.modules.security.user.SecurityUser;
import xiaozhi.modules.device.service.DeviceDiagnosticsService;
import xiaozhi.modules.device.service.DeviceVoiceConfigService;

@RestController
@RequiredArgsConstructor
public class DeviceDiagnosticsController {
    private final DeviceDiagnosticsService service;
    private final DeviceVoiceConfigService voiceConfig;
    // /config/** is authenticated exclusively with the existing voice-server credential.
    @PostMapping("/config/device-diagnostics")
    public Result<Void> ingest(@RequestBody DeviceDiagnosticsService.Batch body, HttpServletResponse response) throws Exception {
        service.ingest(body);
        response.setHeader("X-Voice-Timing-Schema", "2");
        return new Result<>();
    }
    @GetMapping("/device/diagnostics/{mac}")
    @RequiresPermissions("sys:role:normal")
    public Result<Object> read(@PathVariable String mac) throws Exception { return new Result<Object>().ok(service.read(mac)); }

    @GetMapping("/device/diagnostics/{mac}/hardware")
    @RequiresPermissions("sys:role:normal")
    public Result<Object> hardware(@PathVariable String mac) {
        return new Result<Object>().ok(service.readHardware(mac));
    }

    @GetMapping("/device/agent/{agentId}/voice-config")
    @RequiresPermissions("sys:role:normal")
    public Result<DeviceVoiceConfigService.RoleConfig> voiceConfig(@PathVariable String agentId) throws Exception {
        return new Result<DeviceVoiceConfigService.RoleConfig>().ok(voiceConfig.read(agentId, SecurityUser.getUserId()));
    }
}

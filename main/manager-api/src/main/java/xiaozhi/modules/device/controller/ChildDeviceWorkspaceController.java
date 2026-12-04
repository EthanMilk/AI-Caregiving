package xiaozhi.modules.device.controller;

import java.util.List;
import org.apache.shiro.authz.annotation.RequiresPermissions;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import xiaozhi.common.utils.Result;
import xiaozhi.modules.device.service.ChildDeviceWorkspaceService;
import xiaozhi.modules.device.service.ChildDeviceWorkspaceService.DeviceContext;
import xiaozhi.modules.device.service.ChildDeviceWorkspaceService.Setup;
import xiaozhi.modules.device.service.ChildDeviceWorkspaceService.SetupRequest;
import xiaozhi.modules.security.user.SecurityUser;

@RestController
@RequestMapping("/device")
@RequiresPermissions("sys:role:normal")
public class ChildDeviceWorkspaceController {
    private final ChildDeviceWorkspaceService workspace;

    public ChildDeviceWorkspaceController(ChildDeviceWorkspaceService workspace) {
        this.workspace = workspace;
    }

    @GetMapping("/child-contexts")
    public Result<List<DeviceContext>> contexts() {
        return new Result<List<DeviceContext>>().ok(workspace.devices(SecurityUser.getUserId()));
    }

    @GetMapping("/{deviceId}/child-first-setup")
    public Result<Setup> setup(@PathVariable String deviceId) {
        return new Result<Setup>().ok(workspace.firstSetup(deviceId, SecurityUser.getUserId()));
    }

    @PutMapping("/{deviceId}/child-first-setup")
    public Result<DeviceContext> assign(@PathVariable String deviceId, @RequestBody SetupRequest input) {
        return new Result<DeviceContext>().ok(workspace.assign(deviceId, SecurityUser.getUserId(), input));
    }
}

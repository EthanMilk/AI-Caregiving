package xiaozhi.modules.device.controller;

import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import lombok.RequiredArgsConstructor;
import org.apache.shiro.authz.annotation.RequiresPermissions;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;
import xiaozhi.common.utils.Result;
import xiaozhi.modules.device.service.S31FirstSetupService;
import xiaozhi.modules.security.user.SecurityUser;

@RestController
@RequiredArgsConstructor
public class S31FirstSetupController {
    private final S31FirstSetupService setup;

    @GetMapping("/device/{id}/first-setup")
    @RequiresPermissions("sys:role:normal")
    public Result<S31FirstSetupService.Status> status(@PathVariable String id) {
        return new Result<S31FirstSetupService.Status>().ok(setup.status(id, SecurityUser.getUserId()));
    }

    @PostMapping("/device/{id}/first-setup/approve")
    @RequiresPermissions("sys:role:normal")
    public Result<S31FirstSetupService.Status> approve(@PathVariable String id) {
        return new Result<S31FirstSetupService.Status>().ok(setup.approve(id, SecurityUser.getUserId()));
    }

    // /config/** already requires the Manager API's server credential. Calls
    // additionally carry the revision from the authenticated hardware session.
    @PostMapping("/config/s31-first-setup/{mac}/claim")
    public ResponseEntity<S31FirstSetupService.Capture> claim(@PathVariable String mac,
            @RequestHeader("Device-Revision") String revision) {
        var capture = setup.claim(mac, revision);
        return capture == null ? ResponseEntity.noContent().build() : ResponseEntity.ok(capture);
    }

    @PostMapping(value = "/config/s31-first-setup/{mac}/voice", consumes = MediaType.APPLICATION_OCTET_STREAM_VALUE)
    public ResponseEntity<Void> voice(@PathVariable String mac, @RequestHeader("Device-Revision") String revision,
            @RequestHeader("Enrollment-Attempt") String attempt, HttpServletRequest request) throws IOException {
        int size = request.getContentLength();
        if (size <= 0 || size > S31FirstSetupService.MAX_PCM_BYTES) {
            return ResponseEntity.badRequest().build();
        }
        byte[] pcm = request.getInputStream().readNBytes(size);
        try {
            if (pcm.length != size) return ResponseEntity.badRequest().build();
            return setup.accept(mac, revision, attempt, pcm) ? ResponseEntity.noContent().build()
                    : ResponseEntity.unprocessableEntity().build();
        } finally {
            java.util.Arrays.fill(pcm, (byte) 0);
        }
    }

    @PostMapping("/config/s31-first-setup/{mac}/cancel")
    public ResponseEntity<Void> cancel(@PathVariable String mac, @RequestHeader("Device-Revision") String revision,
            @RequestHeader("Enrollment-Attempt") String attempt) {
        setup.cancel(mac, revision, attempt);
        return ResponseEntity.noContent().build();
    }
}

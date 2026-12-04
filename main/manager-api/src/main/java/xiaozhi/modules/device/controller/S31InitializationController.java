package xiaozhi.modules.device.controller;

import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.util.Arrays;
import org.apache.shiro.authz.annotation.RequiresPermissions;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;
import xiaozhi.common.utils.Result;
import xiaozhi.modules.device.service.S31InitializationService;
import xiaozhi.modules.device.service.S31InitializationService.Display;
import xiaozhi.modules.device.service.S31InitializationService.Status;
import xiaozhi.modules.device.service.S31InitializationService.Take;
import xiaozhi.modules.security.user.SecurityUser;

@RestController
public class S31InitializationController {
    private static final String OWNER = "/device/{id}/initialization";
    private static final String DEVICE = "/config/s31-initialization/{mac}";
    private final S31InitializationService initialization;

    public S31InitializationController(S31InitializationService initialization) {
        this.initialization = initialization;
    }

    public record Name(String petName) {}
    public record Cancel(String reason) {}

    @GetMapping(OWNER)
    @RequiresPermissions("sys:role:normal")
    public Result<Status> status(@PathVariable String id) {
        return new Result<Status>().ok(initialization.status(id, SecurityUser.getUserId()));
    }

    @PutMapping(OWNER + "/name")
    @RequiresPermissions("sys:role:normal")
    public Result<Status> name(@PathVariable String id, @RequestBody Name input) {
        return new Result<Status>().ok(initialization.name(id, SecurityUser.getUserId(), input.petName()));
    }

    @PostMapping(OWNER + "/verify")
    @RequiresPermissions("sys:role:normal")
    public Result<Status> verify(@PathVariable String id) {
        return new Result<Status>().ok(initialization.arm(id, SecurityUser.getUserId()));
    }

    // The existing /config/** filter checks the server credential. These calls also bind to the current board credential.
    @PostMapping(DEVICE + "/claim")
    public ResponseEntity<Take> claim(@PathVariable String mac, @RequestHeader("Device-Revision") String revision) {
        Take take = initialization.claim(mac, revision);
        return take == null ? ResponseEntity.noContent().build() : ResponseEntity.ok(take);
    }

    @PostMapping(DEVICE + "/ready")
    public ResponseEntity<Void> ready(@PathVariable String mac, @RequestHeader("Device-Revision") String revision,
            @RequestHeader("Setup-Attempt") String attempt, @RequestBody Display screen) {
        return initialization.ready(mac, revision, attempt, screen)
                ? ResponseEntity.noContent().build() : ResponseEntity.status(409).build();
    }

    @PostMapping(value = DEVICE + "/voice", consumes = MediaType.APPLICATION_OCTET_STREAM_VALUE)
    public ResponseEntity<Void> voice(@PathVariable String mac, @RequestHeader("Device-Revision") String revision,
            @RequestHeader("Setup-Attempt") String attempt, HttpServletRequest request) throws IOException {
        int length = request.getContentLength();
        if (!S31InitializationService.acceptsPcmLength(length)) {
            return ResponseEntity.badRequest().build();
        }
        byte[] pcm = request.getInputStream().readNBytes(length);
        try {
            if (pcm.length != length) return ResponseEntity.badRequest().build();
            return initialization.compare(mac, revision, attempt, pcm)
                    ? ResponseEntity.noContent().build() : ResponseEntity.unprocessableEntity().build();
        } finally {
            Arrays.fill(pcm, (byte) 0);
        }
    }

    @PostMapping(DEVICE + "/cancel")
    public ResponseEntity<Void> cancel(@PathVariable String mac, @RequestHeader("Device-Revision") String revision,
            @RequestHeader("Setup-Attempt") String attempt, @RequestBody(required = false) Cancel input) {
        initialization.cancel(mac, revision, attempt, input == null ? null : input.reason());
        return ResponseEntity.noContent().build();
    }
}

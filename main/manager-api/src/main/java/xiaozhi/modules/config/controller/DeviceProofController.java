package xiaozhi.modules.config.controller;

import java.util.Map;
import lombok.RequiredArgsConstructor;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import xiaozhi.modules.device.service.DeviceAuthService;

/** /config/** is protected by the service-secret filter. */
@RestController
@RequestMapping("/config/device-auth")
@RequiredArgsConstructor
public class DeviceProofController {
    private final DeviceAuthService auth;
    @PostMapping("/verify")
    public ResponseEntity<Map<String,Object>> verify(@RequestBody Map<String,String> body) {
        String revision=auth.verifyRevision(body.get("mac"),body.get("clientId"),"ws",body.get("challenge"),body.get("proof"),body.get("bodyHash"));
        return revision == null ? ResponseEntity.status(403).body(Map.of("verified", false))
            : ResponseEntity.ok(Map.of("verified", true, "revision", revision));
    }

    @PostMapping("/status")
    public Map<String,Boolean> status(@RequestBody Map<String,String> body) {
        return Map.of("current",auth.isCurrent(body.get("mac"),body.get("revision")));
    }
}

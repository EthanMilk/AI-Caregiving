package xiaozhi.modules.agent.controller;

import org.apache.shiro.authz.annotation.RequiresPermissions;
import org.springframework.http.CacheControl;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import xiaozhi.common.utils.Result;
import xiaozhi.modules.agent.service.S31OwnerComparisonService;
import xiaozhi.modules.agent.service.S31OwnerComparisonService.Comparison;
import xiaozhi.modules.agent.service.S31OwnerComparisonService.Completion;
import xiaozhi.modules.agent.service.S31OwnerComparisonService.Request;
import xiaozhi.modules.agent.service.S31OwnerComparisonService.Subject;
import xiaozhi.modules.agent.service.S31OwnerComparisonService.Availability;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.security.user.SecurityUser;

@RestController
public class S31OwnerComparisonController {
    private static final String OWNER = "/agent/voice-print/{agentId}/comparison";
    private static final String VOICE_SERVER = "/config/s31-owner-comparison";

    private final S31OwnerComparisonService service;

    public S31OwnerComparisonController(S31OwnerComparisonService service) {
        this.service = service;
    }

    @PostMapping(OWNER)
    @RequiresPermissions("sys:role:normal")
    public Result<Comparison> start(@PathVariable String agentId, @RequestBody Request request) {
        return new Result<Comparison>().ok(service.start(SecurityUser.getUserId(), agentId, request.requestId()));
    }

    @GetMapping(OWNER)
    @RequiresPermissions("sys:role:normal")
    public Result<Comparison> latest(@PathVariable String agentId,
                                     @RequestParam(required = false) String requestId) {
        return new Result<Comparison>().ok(service.read(SecurityUser.getUserId(), agentId, requestId));
    }

    public record Status(Double currentThreshold, Comparison comparison, java.util.List<java.util.Map<String,Object>> recent,
                         Availability ownerProfile) {}
    public record Change(Boolean enabled, Long version) {}

    @PutMapping(OWNER + "/profiles/{speakerId}/availability")
    @RequiresPermissions("sys:role:normal")
    public Result<Availability> change(@PathVariable String agentId, @PathVariable String speakerId,
                                       @RequestBody Change change) {
        if (change == null || change.enabled() == null || change.version() == null || change.version() < 0)
            throw new RenException("缺少声纹状态或版本");
        return new Result<Availability>().ok(service.setAvailability(SecurityUser.getUserId(), agentId, speakerId,
                change.enabled(), change.version()));
    }

    @GetMapping(value = OWNER, params = "includeCurrentThreshold=true")
    @RequiresPermissions("sys:role:normal")
    public Result<Status> status(@PathVariable String agentId, @RequestParam(required = false) String requestId) {
        long owner = SecurityUser.getUserId();
        return new Result<Status>().ok(new Status(service.currentThreshold(owner, agentId),
                service.read(owner, agentId, requestId), service.recent(owner, agentId), service.availability(owner, agentId)));
    }

    @GetMapping(OWNER + "/{requestId}/audio")
    @RequiresPermissions("sys:role:normal")
    public ResponseEntity<byte[]> audio(@PathVariable String agentId, @PathVariable String requestId) {
        byte[] wav = service.audio(SecurityUser.getUserId(), agentId, requestId);
        if (wav == null) return ResponseEntity.notFound().build();
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).contentType(MediaType.parseMediaType("audio/wav"))
                .body(wav);
    }

    // Requests under /config/** use the existing voice-server authentication filter.
    @PostMapping(VOICE_SERVER + "/availability")
    public Result<Availability> availability(@RequestBody Subject subject) {
        return new Result<Availability>().ok(service.signedAvailability(subject));
    }

    @PostMapping(VOICE_SERVER + "/claim")
    public Result<String> claim(@RequestBody Subject subject) {
        return new Result<String>().ok(service.claim(subject));
    }

    @PostMapping(VOICE_SERVER + "/complete")
    public Result<Boolean> complete(@RequestBody Completion completion) {
        return new Result<Boolean>().ok(service.complete(completion));
    }
}

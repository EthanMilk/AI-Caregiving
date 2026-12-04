package xiaozhi.modules.agent.controller;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.NoSuchFileException;
import java.nio.file.Path;
import java.util.Map;

import org.apache.shiro.authz.annotation.RequiresPermissions;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RestController;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.ObjectReader;

import xiaozhi.common.utils.Result;
import xiaozhi.modules.agent.dao.AgentDao;
import xiaozhi.modules.device.dao.DeviceDao;
import xiaozhi.modules.security.user.SecurityUser;

@RestController
public class S31OwnerEnrollmentStatusController {
    static final String PENDING_ACCEPTANCE = "PENDING_ACCEPTANCE";
    private static final Logger LOG = LoggerFactory.getLogger(S31OwnerEnrollmentStatusController.class);
    private static final int MAX_STATUS_BYTES = 1024;

    private final AgentDao agentDao;
    private final DeviceDao deviceDao;
    private final ObjectReader statusReader;
    private final Path statusFile;

    public S31OwnerEnrollmentStatusController(AgentDao agentDao, DeviceDao deviceDao, ObjectMapper mapper,
            @Value("${xiaozhi.voiceprint.owner-enrollment-status-file:}") String statusFile) {
        this.agentDao = agentDao;
        this.deviceDao = deviceDao;
        this.statusReader = mapper.readerFor(EnrollmentStatus.class)
                .with(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES, DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
        this.statusFile = statusFile.isBlank() ? null : Path.of(statusFile);
    }

    @GetMapping("/agent/voice-print/owner-enrollment/{agentId}")
    @RequiresPermissions("sys:role:normal")
    public ResponseEntity<Result<Map<String, String>>> get(@PathVariable("agentId") String agentId) {
        var state = findForOwner(SecurityUser.getUserId(), agentId);
        return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(new Result<Map<String, String>>().ok(state));
    }

    Map<String, String> findForOwner(Long ownerId, String agentId) {
        if (ownerId == null || statusFile == null) {
            return null;
        }
        var status = readStatus();
        if (status == null || !ownerId.equals(status.ownerId()) || !agentId.equals(status.agentId())
                || status.deviceId() == null || status.deviceId().isBlank() || !PENDING_ACCEPTANCE.equals(status.state())) {
            return null;
        }
        var agent = agentDao.selectById(agentId);
        if (agent == null || !ownerId.equals(agent.getUserId())) {
            return null;
        }
        var device = deviceDao.selectById(status.deviceId());
        if (device == null || !ownerId.equals(device.getUserId()) || !agentId.equals(device.getAgentId())
                || !"esp-vocat-s31".equals(device.getBoard())) {
            return null;
        }
        return Map.of("state", PENDING_ACCEPTANCE);
    }

    private EnrollmentStatus readStatus() {
        try (var input = Files.newInputStream(statusFile)) {
            var content = input.readNBytes(MAX_STATUS_BYTES + 1);
            if (content.length > MAX_STATUS_BYTES) {
                throw new IOException("Owner enrollment status exceeds its size limit");
            }
            return statusReader.readValue(content);
        } catch (NoSuchFileException ignored) {
            return null;
        } catch (IOException error) {
            LOG.warn("Owner enrollment status could not be read ({})", error.getClass().getSimpleName());
            return null;
        }
    }

    private record EnrollmentStatus(String deviceId, String agentId, Long ownerId, String state) {
    }
}

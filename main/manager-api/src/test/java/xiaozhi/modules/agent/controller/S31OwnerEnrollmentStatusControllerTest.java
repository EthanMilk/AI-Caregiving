package xiaozhi.modules.agent.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import com.fasterxml.jackson.databind.ObjectMapper;

import xiaozhi.modules.agent.dao.AgentDao;
import xiaozhi.modules.agent.entity.AgentEntity;
import xiaozhi.modules.device.dao.DeviceDao;
import xiaozhi.modules.device.entity.DeviceEntity;

class S31OwnerEnrollmentStatusControllerTest {
    @TempDir
    Path directory;

    private final AgentDao agents = mock(AgentDao.class);
    private final DeviceDao devices = mock(DeviceDao.class);
    private Path file;
    private S31OwnerEnrollmentStatusController controller;

    @BeforeEach
    void setUp() throws IOException {
        file = directory.resolve("owner-status.json");
        Files.writeString(file, """
                {"deviceId":"s31","agentId":"original","ownerId":42,"state":"PENDING_ACCEPTANCE"}
                """);
        controller = new S31OwnerEnrollmentStatusController(agents, devices, new ObjectMapper(), file.toString());
    }

    @Test
    void returnsOnlyStateToTheBoundAgentOwner() {
        bindDevice();
        assertEquals(Map.of("state", "PENDING_ACCEPTANCE"), controller.findForOwner(42L, "original"));
    }

    @Test
    void doesNotDiscloseStatusToOtherAccountsOrAgents() {
        assertNull(controller.findForOwner(null, "original"));
        assertNull(controller.findForOwner(43L, "original"));
        assertNull(controller.findForOwner(42L, "different"));
        verifyNoInteractions(agents, devices);
    }

    @Test
    void withdrawsStatusAfterRebindingOrDeletingTheProjection() throws IOException {
        var device = bindDevice();
        device.setAgentId("different");
        assertNull(controller.findForOwner(42L, "original"));

        device.setAgentId("original");
        Files.delete(file);
        assertNull(controller.findForOwner(42L, "original"));
    }

    @Test
    void rejectsAProjectionWithUnexpectedFields() throws IOException {
        Files.writeString(file, """
                {"deviceId":"s31","agentId":"original","ownerId":42,"state":"PENDING_ACCEPTANCE","template":"extra"}
                """);
        assertNull(controller.findForOwner(42L, "original"));
        verifyNoInteractions(agents, devices);
    }

    private DeviceEntity bindDevice() {
        var agent = new AgentEntity();
        agent.setUserId(42L);
        when(agents.selectById("original")).thenReturn(agent);
        var device = new DeviceEntity();
        device.setUserId(42L);
        device.setAgentId("original");
        device.setBoard("esp-vocat-s31");
        when(devices.selectById("s31")).thenReturn(device);
        return device;
    }
}

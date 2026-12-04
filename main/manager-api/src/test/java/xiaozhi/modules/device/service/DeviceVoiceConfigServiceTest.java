package xiaozhi.modules.device.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.agent.service.AgentService;
import xiaozhi.modules.agent.vo.AgentInfoVO;
import xiaozhi.modules.device.entity.DeviceEntity;
import xiaozhi.modules.pet.PetService;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class DeviceVoiceConfigServiceTest {
    private final AgentService agents = mock(AgentService.class);
    private final DeviceService devices = mock(DeviceService.class);
    private final ChildPrimaryDeviceService primary = mock(ChildPrimaryDeviceService.class);
    private final PetService pets = mock(PetService.class);
    private final JdbcTemplate db = mock(JdbcTemplate.class);
    private final ObjectMapper json = new ObjectMapper();
    private final DeviceVoiceConfigService service = new DeviceVoiceConfigService(agents, devices, primary, pets, db, json);

    @Test void appliedRequiresThisReadySessionAndTheSavedVersion() {
        assertEquals("APPLIED", DeviceVoiceConfigService.applicationStatus(8, 8, "READY", true));
        assertEquals("PENDING", DeviceVoiceConfigService.applicationStatus(9, 8, "READY", true));
        assertEquals("LAST_LOADED", DeviceVoiceConfigService.applicationStatus(8, 8, "READY", false));
        assertEquals("LAST_LOADED", DeviceVoiceConfigService.applicationStatus(8, 8, "DISCONNECTED", true));
        assertEquals("LAST_LOADED", DeviceVoiceConfigService.applicationStatus(8, 8, "STALE", true));
    }

    @Test void authorizesTheRoleBeforeReadingPresenceOrCompanionIdentity() {
        when(agents.getAgentById("role", 7L)).thenThrow(new RenException("无权访问"));
        assertThrows(RenException.class, () -> service.read("role", 7L));
        verifyNoInteractions(devices, primary, pets, db);
    }

    @Test void showsTheCurrentPrimaryAndItsLoadedVersionWithoutUsingAFormerBinding() throws Exception {
        String mac = "30:ed:a0:2b:76:d0";
        var agent = new AgentInfoVO();
        agent.setId("role");
        agent.setUserId(11L);
        agent.setAgentName("湾湾小何");
        agent.setCurrentVersionNo(9);
        agent.setTtsModelId("TTS_SF");
        agent.setTtsVoiceId("claire");
        when(agents.getAgentById("role", 11L)).thenReturn(agent);
        when(primary.context(11L, "role")).thenReturn(Map.of("childLinked", true, "primaryMac", mac, "childId", "child"));
        when(pets.configuredCompanionName("child")).thenReturn("元仔");

        var retired = device("retired", "30:ed:a0:2b:76:d1");
        var current = device("current", mac);
        when(devices.getUserDevices(11L, "role")).thenReturn(List.of(retired, current));
        long now = System.currentTimeMillis();
        when(db.queryForList(startsWith("SELECT * FROM ai_device_diagnostic_state"), eq(mac), anyLong()))
                .thenReturn(List.of(Map.of("state", "READY", "connection_id", "session", "last_seen_at", now, "received_at", now)));
        var receipt = new DeviceDiagnosticsService.VoiceConfig("current", "role", 8, now,
                "ASR_FunASR", "LLM_SF", "TTS_SF", "diana");
        when(db.queryForList(startsWith("SELECT connection_id, body_json"), eq(mac), anyLong(), eq("current"), eq("role")))
                .thenReturn(List.of(Map.of("connection_id", "session", "body_json", json.writeValueAsString(receipt))));
        when(db.queryForList(startsWith("SELECT name FROM ai_tts_voice"), eq(String.class), eq("diana"), eq("TTS_SF")))
                .thenReturn(List.of("Diana · 欢快女声"));

        var result = service.read("role", 11L);
        assertEquals("湾湾小何", result.roleName());
        assertEquals("元仔", result.companionName());
        assertEquals(1, result.devices().size());
        var view = result.devices().getFirst();
        assertEquals("current", view.id());
        assertEquals("PENDING", view.status());
        assertEquals(8, view.loaded().version());
        assertEquals("Diana · 欢快女声", view.loaded().voice());
        assertNull(view.playback());
        verify(db, never()).queryForList(startsWith("SELECT * FROM ai_device_diagnostic_state"), eq(retired.getMacAddress()), anyLong());

        when(db.queryForList(startsWith("SELECT JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.voice'))"),
                eq(mac), eq("session"), eq(now)))
                .thenReturn(List.of(Map.of("voice", "claire", "confirmed_at", now + 10L)));
        when(db.queryForList(startsWith("SELECT v.id, v.name"), eq("TTS_SF"), eq("claire"), eq("claire")))
                .thenReturn(List.of(Map.of("id", "claire", "name", "Claire · 温柔女声")));
        var hotVoice = service.read("role", 11L).devices().getFirst();
        assertEquals("PENDING", hotVoice.status());
        assertEquals("Claire · 温柔女声", hotVoice.playback().name());
        assertTrue(hotVoice.playback().matchesSaved());
        assertTrue(hotVoice.playback().currentSession());

        agent.setTtsVoiceId("diana");
        assertFalse(service.read("role", 11L).devices().getFirst().playback().matchesSaved());
        agent.setTtsVoiceId("claire");
        when(db.queryForList(startsWith("SELECT * FROM ai_device_diagnostic_state"), eq(mac), anyLong()))
                .thenReturn(List.of(Map.of("state", "READY", "connection_id", "new-session",
                        "last_seen_at", now, "received_at", now)));
        var previous = service.read("role", 11L).devices().getFirst().playback();
        assertTrue(previous.matchesSaved());
        assertFalse(previous.currentSession());

        when(db.queryForList(startsWith("SELECT JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.voice'))"),
                eq(mac), eq("session"), eq(now)))
                .thenReturn(List.of(Map.of("confirmed_at", now + 20L)));
        assertNull(service.read("role", 11L).devices().getFirst().playback());
    }

    private static DeviceEntity device(String id, String mac) {
        var device = new DeviceEntity();
        device.setId(id);
        device.setMacAddress(mac);
        device.setUserId(11L);
        device.setAgentId("role");
        return device;
    }
}

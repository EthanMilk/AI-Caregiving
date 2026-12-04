package xiaozhi.modules.device.service;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;

class S31FirstSetupServiceTest {
    private static final String MAC = "02:00:00:00:00:11";
    private static final String REVISION = "d".repeat(64);
    private final JdbcTemplate sql = mock(JdbcTemplate.class);
    private final DeviceAuthService auth = mock(DeviceAuthService.class);
    private final S31OwnerVoiceProvider voice = mock(S31OwnerVoiceProvider.class);
    private final S31FirstSetupService service = new S31FirstSetupService(sql, auth, voice);

    @Test
    void validatesTheDeviceNameAndStagesOnlyFromACurrentProof() {
        assertTrue(S31FirstSetupService.validName("测试机 S31"));
        assertTrue(S31FirstSetupService.validName("中".repeat(16)));
        for (String name : List.of("---", " 中", "中".repeat(17), "短\n语", "foo<script>", "🌟", "元\0仔")) {
            assertFalse(S31FirstSetupService.validName(name), name);
        }
        service.stage(MAC, REVISION, "测试机");
        verifyNoInteractions(sql);
        when(auth.isCurrent(MAC, REVISION)).thenReturn(true);
        service.stage(MAC, REVISION, "测试机");
        verify(sql).update(argThat(query -> query.contains("JOIN ai_device_credential")
                && query.contains("ON DUPLICATE KEY UPDATE device_id = ai_s31_first_setup.device_id")),
                eq(REVISION), eq("测试机"), eq(MAC), eq(REVISION));
    }

    @Test
    void nameUpdatesOnlyFromTheBoundOwnerAndEnrollmentRemainsPendingWithoutAProvider() {
        when(auth.isCurrent(MAC, REVISION)).thenReturn(true);
        when(sql.queryForList(anyString(), eq("s31"), eq(3L))).thenReturn(List.of(row(false)));
        assertEquals("unavailable", service.approve("s31", 4L).state());
        verify(sql, never()).update(startsWith("UPDATE ai_device SET alias"), any(), any(), any());
        assertEquals("provider_unavailable", service.approve("s31", 3L).state());
        verify(sql).update("UPDATE ai_device SET alias = ? WHERE id = ? AND user_id = ?", "测试机", "s31", 3L);
        verify(voice, never()).discard(anyString());
    }

    @Test
    void expiredApprovalOrWrongCredentialCannotClaimARecording() {
        when(voice.configured()).thenReturn(true);
        when(sql.queryForList(anyString(), eq(MAC), eq(REVISION))).thenReturn(List.of(row(false)));
        assertNull(service.claim(MAC, REVISION));
        verifyNoInteractions(sql);
        when(auth.isCurrent(MAC, REVISION)).thenReturn(true);
        assertNull(service.claim(MAC, REVISION));
        when(sql.queryForList(anyString(), eq(MAC), eq(REVISION))).thenReturn(List.of(row(true)));
        var capture = service.claim(MAC, REVISION);
        assertNotNull(capture);
        assertTrue(capture.attempt().matches("[0-9a-f]{32}"));
        assertTrue(capture.digits().matches("[0-9]{4}"));
        verify(sql).update(contains("approved_until = NULL"), eq(capture.attempt()), eq("s31"));
    }

    private static Map<String, Object> row(boolean approved) {
        var row = new HashMap<String, Object>();
        row.put("id", "s31");
        row.put("device_name", "测试机");
        row.put("mac_address", MAC);
        row.put("credential_revision", REVISION);
        row.put("approved", approved);
        row.put("recording", false);
        return row;
    }
}

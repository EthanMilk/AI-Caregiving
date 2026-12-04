package xiaozhi.modules.device.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.Duration;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.jdbc.core.JdbcTemplate;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class DeviceAuthServiceTest {
    private static final String MAC="30:ed:a0:2b:76:d0", CLIENT="test-device-uuid";
    @SuppressWarnings("unchecked")
    @Test void provisionEncryptsAndProofBindsBodyPurposeIdentityAndIsOneUse() throws Exception {
        var db=mock(JdbcTemplate.class);var redis=mock(StringRedisTemplate.class);
        ValueOperations<String,String> ops=mock(ValueOperations.class);when(redis.opsForValue()).thenReturn(ops);
        when(ops.setIfAbsent(anyString(),eq("used"),any(Duration.class))).thenReturn(true,false);
        var sealed=new AtomicReference<String>();
        when(db.update(startsWith("INSERT INTO ai_device_credential"),eq(MAC),eq("device-row"),anyString())).thenAnswer(i->{sealed.set(i.getArgument(3));return 1;});
        when(db.queryForList(startsWith("SELECT c.sealed_key"),eq(MAC))).thenAnswer(i->List.of(Map.of("sealed_key",sealed.get())));
        var auth=new DeviceAuthService(db,redis,new ObjectMapper(),"a".repeat(64));
        String key=auth.provision(MAC,"device-row").get("device_key");assertNotNull(sealed.get());assertFalse(sealed.get().contains(key));
        String challenge=auth.challenge(MAC,CLIENT,"ota"),bodyHash=DeviceAuthService.sha256("{\"board\":\"sparkbot\"}");
        String proof=DeviceAuthService.hmac(HexFormat.of().parseHex(key),DeviceAuthService.canonical(MAC,CLIENT,"ota",challenge,bodyHash));
        assertFalse(auth.verify(MAC,CLIENT,"ota",challenge,proof,DeviceAuthService.sha256("changed")));
        assertFalse(auth.verify(MAC,"other-client","ota",challenge,proof,bodyHash));
        assertFalse(auth.verify("30:ed:a0:2b:76:d1",CLIENT,"ota",challenge,proof,bodyHash));
        assertFalse(auth.verify(MAC,CLIENT,"ws",challenge,proof,bodyHash));
        assertFalse(auth.verify(MAC,CLIENT,"ota",challenge,"0".repeat(64),bodyHash));
        verifyNoInteractions(ops);
        String revision = auth.verifyRevision(MAC,CLIENT,"ota",challenge,proof,bodyHash);
        assertNotNull(revision);
        assertTrue(auth.isCurrent(MAC, revision));
        assertFalse(auth.verify(MAC,CLIENT,"ota",challenge,proof,bodyHash));
        verify(ops,times(2)).setIfAbsent(anyString(),eq("used"),any(Duration.class));
        auth.provision(MAC,"device-row");
        assertFalse(auth.isCurrent(MAC, revision));
        auth.revoke(MAC);verify(db).update("DELETE FROM ai_device_credential WHERE mac=?",MAC);
    }
    @Test void malformedMissingAndUnprovisionedProofsFailClosed() {
        var db=mock(JdbcTemplate.class);var redis=mock(StringRedisTemplate.class);
        var auth=new DeviceAuthService(db,redis,new ObjectMapper(),"a".repeat(64));
        assertFalse(auth.verify(MAC,CLIENT,"ws",null,null,null));
        assertFalse(auth.verify(MAC,CLIENT,"ws","payload.signature","0".repeat(64),"0".repeat(64)));
        assertFalse(auth.verify(MAC,"client\nforged","ws","x","0".repeat(64),"0".repeat(64)));
        verifyNoInteractions(db,redis);
    }
}

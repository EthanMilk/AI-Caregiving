package xiaozhi.modules.device.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.spec.ECGenParameterSpec;
import java.util.*;
import javax.crypto.*;
import javax.crypto.spec.*;
import org.junit.jupiter.api.Test;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.jdbc.core.JdbcTemplate;
import xiaozhi.common.exception.RenException;
import xiaozhi.common.redis.RedisUtils;
import xiaozhi.modules.device.dto.DeviceReportReqDTO;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.NullSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.test.util.ReflectionTestUtils;

class DeviceEnrollmentServiceTest {
    private static final String MAC="02:00:00:00:00:31", CLIENT="enrollment-device-uuid";
    private final JdbcTemplate db=mock(JdbcTemplate.class);
    private final StringRedisTemplate redis=mock(StringRedisTemplate.class);
    private final RedisUtils legacy=mock(RedisUtils.class);
    private final DeviceAuthService auth=mock(DeviceAuthService.class);
    private final ObjectMapper json=new ObjectMapper();
    private final DeviceEnrollmentService service=new DeviceEnrollmentService(db,redis,legacy,auth,json);

    @ParameterizedTest @NullSource @ValueSource(strings={"","02:00:00:00:01:01"})
    void onlyRealPrimaryChangeRefreshesTheVoiceReadinessEpoch(String retired) {
        var primary=mock(ChildPrimaryDeviceService.class);ReflectionTestUtils.setField(service,"primaryDevices",primary);
        when(primary.mayDeliver(MAC,CLIENT,"pub")).thenReturn(true);
        when(db.queryForList(startsWith("SELECT envelope,credential_revision"),eq(MAC),eq(CLIENT),eq("pub")))
            .thenReturn(List.of(Map.of("envelope","{}","credential_revision","current")));
        when(auth.isCredentialRevision(MAC,"current")).thenReturn(true);
        when(db.queryForList(startsWith("SELECT credential_revision FROM ai_device_enrollment"),eq(MAC)))
            .thenReturn(List.of(Map.of("credential_revision","current")));
        when(primary.confirm(MAC,CLIENT,"pub","current")).thenReturn(retired);
        service.confirm(MAC,CLIENT,"pub");
        if(retired==null)verify(db).update(startsWith("UPDATE ai_device_enrollment SET confirmed_at=COALESCE"),eq(MAC),eq(CLIENT),eq("pub"));
        else verify(db).update(startsWith("UPDATE ai_device_enrollment SET confirmed_at=CURRENT_TIMESTAMP(3),updated_at="),eq(MAC),eq(CLIENT),eq("pub"));
        if(retired!=null && !retired.isEmpty())verify(auth).refreshAuthorization(retired);
        else verify(auth,never()).refreshAuthorization(any());
    }

    @Test void onlyPhysicalPrivateKeyCanDecryptAndIdentityTamperingFails() throws Exception {
        var gen=KeyPairGenerator.getInstance("EC");gen.initialize(new ECGenParameterSpec("secp256r1"));
        var device=gen.generateKeyPair();String pub=DeviceEnrollmentService.encodePublic(device.getPublic());
        byte[] expected=new byte[32];new SecureRandom().nextBytes(expected);
        Map<String,String> env=service.wrap(MAC,CLIENT,pub,expected.clone());
        assertEquals(DeviceEnrollmentService.ALGORITHM,env.get("algorithm"));
        assertFalse(json.writeValueAsString(env).contains(HexFormat.of().formatHex(expected)));
        byte[] serverPoint=HexFormat.of().parseHex(env.get("server_public_key"));
        var params=AlgorithmParameters.getInstance("EC");params.init(new ECGenParameterSpec("secp256r1"));
        var point=new java.security.spec.ECPoint(new java.math.BigInteger(1,Arrays.copyOfRange(serverPoint,1,33)),new java.math.BigInteger(1,Arrays.copyOfRange(serverPoint,33,65)));
        var peer=KeyFactory.getInstance("EC").generatePublic(new java.security.spec.ECPublicKeySpec(point,params.getParameterSpec(java.security.spec.ECParameterSpec.class)));
        var agreement=KeyAgreement.getInstance("ECDH");agreement.init(device.getPrivate());agreement.doPhase(peer,true);
        byte[] context=DeviceEnrollmentService.aad(MAC,CLIENT,pub).getBytes(StandardCharsets.UTF_8);
        byte[] aes=DeviceEnrollmentService.hkdf(agreement.generateSecret(),HexFormat.of().parseHex(env.get("salt")),context);
        var cipher=Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE,new SecretKeySpec(aes,"AES"),new GCMParameterSpec(128,HexFormat.of().parseHex(env.get("nonce"))));cipher.updateAAD(context);
        assertArrayEquals(expected,cipher.doFinal(HexFormat.of().parseHex(env.get("ciphertext"))));
        cipher.init(Cipher.DECRYPT_MODE,new SecretKeySpec(aes,"AES"),new GCMParameterSpec(128,HexFormat.of().parseHex(env.get("nonce"))));
        cipher.updateAAD(DeviceEnrollmentService.aad(MAC,"other-client",pub).getBytes(StandardCharsets.UTF_8));
        assertThrows(AEADBadTagException.class,()->cipher.doFinal(HexFormat.of().parseHex(env.get("ciphertext"))));
    }
    @Test void hkdfMatchesRfc5869Sha256FirstBlock() throws Exception {
        byte[] ikm=new byte[22];Arrays.fill(ikm,(byte)0x0b);
        byte[] actual=DeviceEnrollmentService.hkdf(ikm,HexFormat.of().parseHex("000102030405060708090a0b0c"),HexFormat.of().parseHex("f0f1f2f3f4f5f6f7f8f9"));
        assertEquals("3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf",HexFormat.of().formatHex(actual));
    }
    @SuppressWarnings("unchecked")
    @Test void anotherOwnerOrAgentCannotRecoverCredential() throws Exception {
        ValueOperations<String,String> ops=mock(ValueOperations.class);when(redis.opsForValue()).thenReturn(ops);
        when(ops.increment(anyString())).thenReturn(1L);
        when(ops.get("device:enrollment:code:123456")).thenReturn(json.writeValueAsString(Map.of("mac",MAC,"client",CLIENT,"public_key","04"+"1".repeat(128))));
        when(db.queryForList(startsWith("SELECT id FROM ai_agent"),eq("agent"),eq(7L))).thenReturn(List.of(Map.of("id","agent")));
        when(db.queryForList(startsWith("SELECT id,user_id,agent_id"),eq(MAC))).thenReturn(List.of(Map.of("id",MAC,"user_id",8L,"agent_id","agent")));
        assertThrows(RenException.class,()->service.bindIfPending(7L,"agent","123456"));
        verifyNoInteractions(auth);verify(db,never()).update(anyString(),any(Object[].class));
        when(db.queryForList(startsWith("SELECT id,user_id,agent_id"),eq(MAC))).thenReturn(List.of(Map.of("id",MAC,"user_id",7L,"agent_id","other-agent")));
        assertThrows(RenException.class,()->service.bindIfPending(7L,"agent","123456"));verifyNoInteractions(auth);
    }
    @Test void changedCredentialRevisionMakesOldEnvelopeUndeliverable() {
        when(db.queryForList(startsWith("SELECT envelope,credential_revision"),eq(MAC),eq(CLIENT),eq("public"))).thenReturn(List.of(Map.of("envelope","{}","credential_revision","old")));
        when(auth.isCredentialRevision(MAC,"old")).thenReturn(false);
        assertNull(service.delivery(MAC,CLIENT,"public"));
    }
    @Test void missingOrMalformedPublicKeyDoesNotStartEnrollment() {
        var dto=new DeviceReportReqDTO();assertNull(DeviceEnrollmentService.publicKey(dto));
        dto.setEnrollment(Map.of("public_key","private-key"));assertNull(DeviceEnrollmentService.publicKey(dto));
    }
    @Test void authenticationAndFreshVoiceLeaseAreSeparateReceipts() {
        long now=System.currentTimeMillis();
        when(db.queryForList(startsWith("SELECT d.id,d.mac_address"),eq(MAC),eq(7L)))
            .thenReturn(List.of(Map.of("id",MAC,"mac_address",MAC,"confirmed_at",new Date(),"credential_revision","current","enrolled_at",now-1000)));
        when(auth.isCurrent(MAC,"current")).thenReturn(true);
        when(db.queryForList(startsWith("SELECT state,started_at"),eq(MAC)))
            .thenReturn(List.of(Map.of("state","READY","started_at",now-500,"last_seen_at",now-46000,"received_at",now)));
        assertEquals("AUTHENTICATED",service.status(7L,MAC).get("status"));
        when(db.queryForList(startsWith("SELECT state,started_at"),eq(MAC)))
            .thenReturn(List.of(Map.of("state","READY","started_at",now-500,"last_seen_at",now,"received_at",now)));
        assertEquals("VOICE_READY",service.status(7L,MAC).get("status"));
        when(db.queryForList(startsWith("SELECT state,started_at"),eq(MAC)))
            .thenReturn(List.of(Map.of("state","READY","started_at",now-2000,"last_seen_at",now,"received_at",now)));
        assertFalse((Boolean)service.status(7L,MAC).get("voiceConnected"));
    }
}

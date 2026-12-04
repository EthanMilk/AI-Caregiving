package xiaozhi.modules.device.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Duration;
import java.util.Base64;
import java.util.HexFormat;
import java.util.Map;
import javax.crypto.Cipher;
import javax.crypto.Mac;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

/** Physical provisioning + one-use challenge proof, independent of public MAC/UUID. */
@Service
public class DeviceAuthService {
    private static final org.slf4j.Logger LOG = org.slf4j.LoggerFactory.getLogger(DeviceAuthService.class);
    private final JdbcTemplate db;
    private final StringRedisTemplate redis;
    private final ObjectMapper json;
    private final String masterKey;
    private final SecureRandom random = new SecureRandom();
    @org.springframework.beans.factory.annotation.Autowired
    private DeviceControlBridge deviceControl;
    @org.springframework.beans.factory.annotation.Autowired
    private ChildPrimaryDeviceService primaryDevices;
    private static final Base64.Encoder B64 = Base64.getUrlEncoder().withoutPadding();
    private static final Base64.Decoder UNB64 = Base64.getUrlDecoder();

    public DeviceAuthService(JdbcTemplate db, StringRedisTemplate redis, ObjectMapper json,
            @Value("${device.auth.master-key:}") String masterKey) {
        this.db=db;this.redis=redis;this.json=json;this.masterKey=masterKey;
    }
    private byte[] master() {
        if (masterKey == null || !masterKey.matches("[0-9a-fA-F]{64}"))
            throw new IllegalStateException("DEVICE_AUTH_NOT_CONFIGURED");
        return HexFormat.of().parseHex(masterKey);
    }
    private byte[] randomBytes(int count) { byte[] bytes=new byte[count];random.nextBytes(bytes);return bytes; }
    private static String identity(String mac) { return DeviceDiagnosticsService.mac(mac); }
    private static void scope(String client,String purpose) {
        if (client==null || !client.matches("[A-Za-z0-9_.:@-]{1,160}") || !java.util.Set.of("ota","ws","companion").contains(purpose))
            throw new IllegalArgumentException("INVALID_DEVICE_AUTH_SCOPE");
    }
    public String challenge(String address,String client,String purpose) {
        String mac=identity(address);scope(client,purpose);
        try {
            String payload=B64.encodeToString(json.writeValueAsBytes(Map.of("mac",mac,"client",client,"purpose",purpose,
                "at",System.currentTimeMillis(),"nonce",B64.encodeToString(randomBytes(24)))));
            return payload+"."+hmac(master(),payload);
        } catch (Exception e) { throw new IllegalStateException("DEVICE_AUTH_UNAVAILABLE"); }
    }
    /** Called only after the controller checks device ownership. The key is returned once. */
    @Transactional
    public Map<String,String> provision(String address,String deviceId) {
        String mac=identity(address),key=HexFormat.of().formatHex(randomBytes(32));
        try {
            byte[] iv=randomBytes(12);var cipher=Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.ENCRYPT_MODE,new SecretKeySpec(master(),"AES"),new GCMParameterSpec(128,iv));
            cipher.updateAAD(mac.getBytes(StandardCharsets.UTF_8));
            byte[] encrypted=cipher.doFinal(HexFormat.of().parseHex(key));
            String sealed=B64.encodeToString(iv)+"."+B64.encodeToString(encrypted);
            db.update("INSERT INTO ai_device_credential(mac,device_id,sealed_key) VALUES(?,?,?) ON DUPLICATE KEY UPDATE device_id=VALUES(device_id),sealed_key=VALUES(sealed_key),updated_at=CURRENT_TIMESTAMP(3)",mac,deviceId,sealed);
            revalidateAfterCommit(mac);
            return Map.of("mac",mac,"device_key",key,"algorithm","HMAC-SHA256","status","PROVISIONING_REQUIRED");
        } catch (Exception e) { throw new IllegalStateException("DEVICE_PROVISIONING_FAILED"); }
    }
    public void revoke(String address) {
        String mac = identity(address);
        db.update("DELETE FROM ai_device_credential WHERE mac=?", mac);
        revalidateAfterCommit(mac);
    }

    private void revalidateAfterCommit(String mac) {
        if (deviceControl == null) return;
        Runnable notify = () -> {
            try {
                deviceControl.revalidate(mac);
            } catch (RuntimeException error) {
                LOG.warn("Device session revalidation push unavailable; gateway will recheck");
            }
        };
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
                @Override public void afterCommit() { notify.run(); }
            });
        } else {
            notify.run();
        }
    }

    private String sealedCredential(String mac) {
        var rows=db.queryForList("SELECT c.sealed_key FROM ai_device_credential c JOIN ai_device d ON BINARY d.id=BINARY c.device_id AND BINARY d.mac_address=BINARY c.mac WHERE c.mac=?",mac);
        return rows.size() == 1 ? rows.getFirst().get("sealed_key").toString() : null;
    }

    public boolean isCurrent(String address, String revision) {
        return isCredentialRevision(address,revision) && (primaryDevices==null || primaryDevices.isActive(address));
    }

    /** Encryption-envelope freshness does not by itself authorize voice access. */
    public boolean isCredentialRevision(String address, String revision) {
        if (revision == null || !revision.matches("[0-9a-f]{64}")) return false;
        String sealed = sealedCredential(identity(address));
        return sealed != null && equal(sha256(sealed), revision);
    }

    private byte[] credential(String mac, String record) throws Exception {
        String[] sealed=record.split("\\.",-1);
        if (sealed.length!=2) throw new IllegalStateException("INVALID_DEVICE_CREDENTIAL");
        var cipher=Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE,new SecretKeySpec(master(),"AES"),new GCMParameterSpec(128,UNB64.decode(sealed[0])));
        cipher.updateAAD(mac.getBytes(StandardCharsets.UTF_8));return cipher.doFinal(UNB64.decode(sealed[1]));
    }
    public boolean verify(String address,String client,String purpose,String challenge,String proof,String bodyHash) {
        return verifyRevision(address, client, purpose, challenge, proof, bodyHash) != null;
    }

    public String verifyRevision(String address,String client,String purpose,String challenge,String proof,String bodyHash) {
        try {
            String mac=identity(address);scope(client,purpose);
            if(primaryDevices!=null && !primaryDevices.mayAuthenticate(mac,client,purpose))return null;
            if (challenge==null || challenge.length()>1024 || proof==null || !proof.matches("[0-9a-f]{64}")
                    || bodyHash==null || !bodyHash.matches("[0-9a-f]{64}")) return null;
            String[] parts=challenge.split("\\.",-1);
            if (parts.length!=2 || !equal(hmac(master(),parts[0]),parts[1])) return null;
            Map<String,Object> data=json.readValue(UNB64.decode(parts[0]),new TypeReference<>(){});
            long age=System.currentTimeMillis()-((Number)data.get("at")).longValue();
            if (age<0 || age>120000 || !mac.equals(data.get("mac")) || !client.equals(data.get("client")) || !purpose.equals(data.get("purpose"))) return null;
            String sealed = sealedCredential(mac);
            if (sealed == null || !equal(hmac(credential(mac, sealed),canonical(mac,client,purpose,challenge,bodyHash)),proof)) return null;
            // Consume only a correctly signed proof, atomically across API workers.
            return Boolean.TRUE.equals(redis.opsForValue().setIfAbsent("device:proof:"+sha256(challenge),"used",Duration.ofSeconds(180)))
                ? sha256(sealed) : null;
        } catch (Exception e) { return null; }
    }
    public void refreshAuthorization(String mac) { if(mac!=null)revalidateAfterCommit(mac); }

    /** Binds a wake profile to the device key and the verified one-use companion request. */
    public String companionPlanProof(String address, String revision, String challenge, String payload) {
        try {
            String mac = identity(address), sealed = sealedCredential(mac);
            if (sealed == null || !equal(sha256(sealed), revision)) return null;
            return hmac(credential(mac, sealed), "xiaozhi-s31-plan-v1\n" + challenge + "\n" + payload);
        } catch (Exception unavailable) { return null; }
    }
    String companionWakeProof(String address, String revision, String challenge, String profileRevision,
                              String name, String pinyin) {
        try {
            String mac = identity(address), sealed = sealedCredential(mac);
            if (sealed == null || !equal(sha256(sealed), revision)) return null;
            return hmac(credential(mac, sealed), "xiaozhi-s31-wake-profile-v1\n" + challenge + "\n"
                    + profileRevision + "\n" + name + "\n" + pinyin);
        } catch (Exception unavailable) {
            return null;
        }
    }

    public static String canonical(String mac,String client,String purpose,String challenge,String bodyHash) {
        return "xiaozhi-device-v1\n"+purpose+"\n"+mac+"\n"+client+"\n"+challenge+"\n"+bodyHash;
    }
    public static String sha256(String data) {
        return sha256(data.getBytes(StandardCharsets.UTF_8));
    }
    public static String sha256(byte[] data) {
        try {return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(data));}
        catch(Exception e){throw new IllegalStateException("HASH_UNAVAILABLE");}
    }
    static String hmac(byte[] key,String data) throws Exception {
        var mac=Mac.getInstance("HmacSHA256");mac.init(new SecretKeySpec(key,"HmacSHA256"));
        return HexFormat.of().formatHex(mac.doFinal(data.getBytes(StandardCharsets.UTF_8)));
    }
    private static boolean equal(String a,String b) {return MessageDigest.isEqual(a.getBytes(StandardCharsets.UTF_8),b.getBytes(StandardCharsets.UTF_8));}
}

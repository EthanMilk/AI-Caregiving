package xiaozhi.modules.device.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.interfaces.ECPublicKey;
import java.security.spec.*;
import java.time.Duration;
import java.util.*;
import javax.crypto.Cipher;
import javax.crypto.KeyAgreement;
import javax.crypto.Mac;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import xiaozhi.common.exception.RenException;
import xiaozhi.common.redis.RedisKeys;
import xiaozhi.common.redis.RedisUtils;
import xiaozhi.modules.device.dto.DeviceReportReqDTO;
import xiaozhi.modules.device.dto.DeviceReportRespDTO;

/** A physical code authorizes an encrypted, owner-scoped credential handoff. */
@Service
public class DeviceEnrollmentService {
    @org.springframework.beans.factory.annotation.Autowired
    private ChildPrimaryDeviceService primaryDevices;
    public static final String ALGORITHM = "P256-HKDF-SHA256-AES256GCM";
    private static final String PREFIX = "device:enrollment:";
    private static final Duration TTL = Duration.ofMinutes(10);
    private final JdbcTemplate db;
    private final StringRedisTemplate redis;
    private final RedisUtils legacy;
    private final DeviceAuthService auth;
    private final ObjectMapper json;
    private final SecureRandom random = new SecureRandom();

    public DeviceEnrollmentService(JdbcTemplate db, StringRedisTemplate redis, RedisUtils legacy,
            DeviceAuthService auth, ObjectMapper json) {
        this.db = db; this.redis = redis; this.legacy = legacy; this.auth = auth; this.json = json;
    }

    public static String publicKey(DeviceReportReqDTO report) {
        String key = report == null || report.getEnrollment() == null ? null
                : report.getEnrollment().get("public_key");
        if (key == null || !key.matches("04[0-9a-f]{128}")) return null;
        try { decodePublic(key); return key; } catch (Exception e) { return null; }
    }

    private static String mac(String address) { return DeviceDiagnosticsService.mac(address); }
    private static void client(String value) {
        if (value == null || !value.matches("[A-Za-z0-9_.:@-]{1,160}"))
            throw new RenException("设备标识无效");
    }
    private String text(Map<String, ?> map, String name) {
        Object value = map.get(name); return value instanceof String s ? s : "";
    }
    private Map<String, Object> pending(String code) {
        if (code == null || !code.matches("[0-9]{6}")) return null;
        String raw = redis.opsForValue().get(PREFIX + "code:" + code);
        if (raw == null) return null;
        try { return json.readValue(raw, new TypeReference<>() {}); }
        catch (Exception e) { throw new RenException("设备配对信息无效，请重新获取验证码"); }
    }
    private void limit(String key, long maximum) {
        String name = PREFIX + "limit:" + key;
        Long count = redis.opsForValue().increment(name);
        if (count != null && count == 1) redis.expire(name, TTL);
        if (count == null || count > maximum) throw new RenException("配对请求过多，请稍后重试");
    }

    public DeviceReportRespDTO.Activation start(String address, String clientId,
            DeviceReportReqDTO report, String consoleUrl, boolean recovery) {
        String addressKey = mac(address), pub = publicKey(report); client(clientId);
        if (pub == null) throw new RenException("设备配对公钥无效，请更新固件");
        String session = DeviceAuthService.sha256(addressKey + "\n" + clientId + "\n" + pub);
        String sessionKey = PREFIX + "session:" + session;
        String code = redis.opsForValue().get(sessionKey);
        Map<String, Object> saved = pending(code);
        if (saved != null && (!addressKey.equals(text(saved,"mac")) ||
                !clientId.equals(text(saved,"client")) || !pub.equals(text(saved,"public_key")))) saved=null;
        if (saved == null) {
            limit("start:" + addressKey, 12);
            for (int attempt = 0; attempt < 32; attempt++) {
                String candidate = String.format(Locale.ROOT, "%06d", random.nextInt(1_000_000));
                if (!legacy.setIfAbsent(RedisKeys.getOtaActivationCode(candidate), "enroll:" + session,
                        TTL.toSeconds())) continue;
                var data = new LinkedHashMap<String, Object>();
                data.put("mac", addressKey); data.put("client", clientId); data.put("public_key", pub);
                data.put("board", report.getBoard() == null ? "unknown" : report.getBoard().getType());
                data.put("version", report.getApplication() == null ? "unknown" : report.getApplication().getVersion());
                data.put("state", "WAITING");
                try {
                    redis.opsForValue().set(PREFIX + "code:" + candidate, json.writeValueAsString(data), TTL);
                    if (Boolean.TRUE.equals(redis.opsForValue().setIfAbsent(sessionKey, candidate, TTL))) {
                        code = candidate; saved = data; break;
                    }
                    String winner = redis.opsForValue().get(sessionKey);
                    Map<String, Object> winnerData = pending(winner);
                    if (winnerData != null && addressKey.equals(text(winnerData,"mac")) &&
                            clientId.equals(text(winnerData,"client")) && pub.equals(text(winnerData,"public_key"))) {
                        redis.delete(PREFIX + "code:" + candidate);
                        legacy.delete(RedisKeys.getOtaActivationCode(candidate));
                        code = winner; saved = winnerData; break;
                    }
                    // An expired/stale session pointer is harmless; replace it with this complete record.
                    redis.opsForValue().set(sessionKey, candidate, TTL);
                    code = candidate; saved = data; break;
                } catch (Exception e) { throw new RenException("暂时无法生成配对码，请稍后重试"); }
            }
        }
        if (saved == null) throw new RenException("暂时无法生成配对码，请稍后重试");
        var result = new DeviceReportRespDTO.Activation();
        result.setCode(code); result.setChallenge(addressKey);
        String heading = recovery ? "请在原智能体中恢复设备连接" : "请在设备管理中输入六位码";
        result.setMessage(heading + "\n" + consoleUrl + "\n" + code);
        return result;
    }

    /** Returns false only for a non-enrollment (legacy) code. */
    @Transactional
    public boolean bindIfPending(Long userId, String agentId, String code) {
        return bindPending(userId,agentId,code,false,null,null);
    }

    @Transactional
    public Map<String,Object> replacePending(Long userId,String agentId,String code,String expectedMac,Long generation) {
        var data=pending(code);
        if(data==null || primaryDevices==null || !bindPending(userId,agentId,code,true,expectedMac,generation))
            throw new RenException("换机需要新版设备屏幕上的有效六位码");
        return status(userId,text(data,"mac"));
    }

    private boolean bindPending(Long userId,String agentId,String code,boolean replacement,String expectedMac,Long generation) {
        if (userId == null) throw new RenException("请先登录");
        limit("bind:" + userId, 60);
        Map<String, Object> data = pending(code);
        if (data == null) return false;
        var agents = db.queryForList("SELECT id FROM ai_agent WHERE id=? AND user_id=? FOR UPDATE", agentId, userId);
        if (agents.size() != 1) throw new RenException("智能体不存在或无权访问");
        String address = text(data, "mac"), clientId = text(data, "client"), pub = text(data, "public_key");
        var devices = db.queryForList("SELECT id,user_id,agent_id FROM ai_device WHERE mac_address=? FOR UPDATE", address);
        if (devices.size() > 1) throw new RenException("设备记录异常，请联系管理员");
        String deviceId = address;
        if (!devices.isEmpty()) {
            var device = devices.getFirst(); deviceId = device.get("id").toString();
            if (!userId.toString().equals(String.valueOf(device.get("user_id"))))
                throw new RenException("设备已绑定其他账号");
            if (!agentId.equals(String.valueOf(device.get("agent_id"))))
                throw new RenException("请在设备原智能体中恢复连接");
        }
        String transfer=primaryDevices==null?null:primaryDevices.prepare(userId,agentId,address,clientId,pub,replacement,expectedMac,generation,code);
        if(devices.isEmpty()) {
            db.update("INSERT INTO ai_device(id,user_id,agent_id,mac_address,board,app_version,auto_update,creator,updater,create_date,update_date) VALUES(?,?,?,?,?,?,0,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)",
                    deviceId, userId, agentId, address, text(data,"board"), text(data,"version"), userId, userId);
        }
        // A retry of the same approved physical session must not rotate its key.
        if (delivery(address, clientId, pub) == null) {
            Map<String, String> provisioned = auth.provision(address, deviceId);
            Map<String, String> envelope = wrap(address, clientId, pub,
                    HexFormat.of().parseHex(provisioned.get("device_key")));
            var credentials = db.queryForList("SELECT sealed_key FROM ai_device_credential WHERE mac=?", address);
            if (credentials.size() != 1) throw new RenException("设备身份配置失败");
            String revision = DeviceAuthService.sha256(credentials.getFirst().get("sealed_key").toString());
            try {
                db.update("INSERT INTO ai_device_enrollment(mac,client_id,public_key,envelope,credential_revision,confirmed_at) VALUES(?,?,?,?,?,NULL) ON DUPLICATE KEY UPDATE client_id=VALUES(client_id),public_key=VALUES(public_key),envelope=VALUES(envelope),credential_revision=VALUES(credential_revision),confirmed_at=NULL,updated_at=CURRENT_TIMESTAMP(3)",
                        address, clientId, pub, json.writeValueAsString(envelope), revision);
            } catch (Exception e) { throw new RenException("设备身份配置失败"); }
        }
        if(transfer!=null) {
            var rows=db.queryForList("SELECT sealed_key FROM ai_device_credential WHERE mac=?",address);
            if(rows.size()!=1)throw new RenException("设备身份配置失败");
            primaryDevices.approve(transfer,DeviceAuthService.sha256(rows.getFirst().get("sealed_key").toString()));
        }
        legacy.delete(RedisKeys.getAgentDeviceCountById(agentId));
        return true;
    }

    public Map<String, String> delivery(String address, String clientId, String pub) {
        if (pub == null) return null;
        if(primaryDevices!=null && !primaryDevices.mayDeliver(address,clientId,pub))return null;
        var rows = db.queryForList("SELECT envelope,credential_revision FROM ai_device_enrollment WHERE mac=? AND client_id=? AND BINARY public_key=BINARY ?", mac(address), clientId, pub);
        if (rows.size() != 1 || !auth.isCredentialRevision(address, rows.getFirst().get("credential_revision").toString())) return null;
        try { return json.readValue(rows.getFirst().get("envelope").toString(), new TypeReference<>() {}); }
        catch (Exception e) { return null; }
    }

    @Transactional
    public void confirm(String address, String clientId, String pub) {
        if (pub != null && delivery(address, clientId, pub) != null) {
            boolean switched=false;
            if(primaryDevices!=null) {
                var rows=db.queryForList("SELECT credential_revision FROM ai_device_enrollment WHERE mac=?",mac(address));
                if(rows.size()!=1)throw new RenException("设备身份配置失败");
                String old=primaryDevices.confirm(address,clientId,pub,rows.getFirst().get("credential_revision").toString());
                switched=old!=null;
                if(old!=null && !old.isEmpty())auth.refreshAuthorization(old);
            }
            // A reused envelope after a real switch must not inherit an old
            // READY lease. Ordinary signed OTA retries keep their stable epoch.
            if(switched)db.update("UPDATE ai_device_enrollment SET confirmed_at=CURRENT_TIMESTAMP(3),updated_at=CURRENT_TIMESTAMP(3) WHERE mac=? AND client_id=? AND BINARY public_key=BINARY ?",mac(address),clientId,pub);
            else db.update("UPDATE ai_device_enrollment SET confirmed_at=COALESCE(confirmed_at,CURRENT_TIMESTAMP(3)) WHERE mac=? AND client_id=? AND BINARY public_key=BINARY ?", mac(address), clientId, pub);
        }
    }

    public Map<String, Object> receipt(Long userId, String code) {
        var data = pending(code);
        if (data == null) return Map.of("status", "BOUND");
        return status(userId, text(data, "mac"));
    }

    public Map<String, Object> status(Long userId, String address) {
        var rows = db.queryForList("SELECT d.id,d.mac_address,e.confirmed_at,e.credential_revision,UNIX_TIMESTAMP(e.updated_at)*1000 AS enrolled_at FROM ai_device d LEFT JOIN ai_device_enrollment e ON e.mac=d.mac_address WHERE d.mac_address=? AND d.user_id=?", mac(address), userId);
        if (rows.size() != 1) throw new RenException("设备不存在或无权访问");
        var row = rows.getFirst();
        boolean verified = row.get("confirmed_at") != null && row.get("credential_revision") != null
                && auth.isCurrent(address, row.get("credential_revision").toString());
        boolean ready = false;
        if (verified) {
            var diagnostics=db.queryForList("SELECT state,started_at,last_seen_at,received_at FROM ai_device_diagnostic_state WHERE mac=?",mac(address));
            if (diagnostics.size()==1) {
                var state=diagnostics.getFirst();
                long seen=Math.min(((Number)state.get("last_seen_at")).longValue(),((Number)state.get("received_at")).longValue());
                long enrolled=row.get("enrolled_at") instanceof Number n ? n.longValue() : Long.MAX_VALUE;
                ready="READY".equals(state.get("state")) && System.currentTimeMillis()-seen<45000 &&
                        ((Number)state.get("started_at")).longValue()>=enrolled;
            }
        }
        return Map.of("mac", row.get("mac_address"), "deviceId", row.get("id"),
                "status", ready ? "VOICE_READY" : verified ? "AUTHENTICATED" : "WAITING_FOR_DEVICE",
                "authenticated", verified, "voiceConnected", ready);
    }

    public static String aad(String address, String clientId, String pub) {
        return "xiaozhi-enrollment-v1\n" + address + "\n" + clientId + "\n" + pub;
    }
    private static PublicKey decodePublic(String hex) throws Exception {
        if (!hex.matches("04[0-9a-f]{128}")) throw new InvalidKeyException();
        byte[] raw = HexFormat.of().parseHex(hex);
        var params = AlgorithmParameters.getInstance("EC"); params.init(new ECGenParameterSpec("secp256r1"));
        var point = new ECPoint(new BigInteger(1, Arrays.copyOfRange(raw,1,33)), new BigInteger(1,Arrays.copyOfRange(raw,33,65)));
        var curve = params.getParameterSpec(ECParameterSpec.class);
        BigInteger prime = ((ECFieldFp)curve.getCurve().getField()).getP();
        BigInteger x = point.getAffineX(), y = point.getAffineY();
        if (x.compareTo(prime)>=0 || y.compareTo(prime)>=0 ||
                !y.multiply(y).mod(prime).equals(x.multiply(x).multiply(x)
                    .add(curve.getCurve().getA().multiply(x)).add(curve.getCurve().getB()).mod(prime)))
            throw new InvalidKeyException("INVALID_ENROLLMENT_POINT");
        var spec = new ECPublicKeySpec(point, curve);
        return KeyFactory.getInstance("EC").generatePublic(spec);
    }
    public static byte[] hkdf(byte[] shared, byte[] salt, byte[] info) throws Exception {
        var h = Mac.getInstance("HmacSHA256"); h.init(new SecretKeySpec(salt, "HmacSHA256"));
        byte[] prk = h.doFinal(shared); h.init(new SecretKeySpec(prk, "HmacSHA256"));
        h.update(info); h.update((byte)1); byte[] result = h.doFinal(); Arrays.fill(prk,(byte)0); return result;
    }
    private static byte[] coordinate(BigInteger value) {
        byte[] raw = value.toByteArray(), out = new byte[32];
        System.arraycopy(raw, Math.max(0,raw.length-32), out, Math.max(0,32-raw.length), Math.min(32,raw.length)); return out;
    }
    public static String encodePublic(PublicKey key) {
        var point = ((ECPublicKey)key).getW(); var hex = HexFormat.of();
        return "04" + hex.formatHex(coordinate(point.getAffineX())) + hex.formatHex(coordinate(point.getAffineY()));
    }
    public Map<String, String> wrap(String address, String clientId, String pub, byte[] key) {
        byte[] shared = null, aes = null;
        try {
            var generator = KeyPairGenerator.getInstance("EC"); generator.initialize(new ECGenParameterSpec("secp256r1"));
            var ephemeral = generator.generateKeyPair(); var agreement = KeyAgreement.getInstance("ECDH");
            agreement.init(ephemeral.getPrivate()); agreement.doPhase(decodePublic(pub),true); shared = agreement.generateSecret();
            byte[] nonce = new byte[12], salt = new byte[32]; random.nextBytes(nonce); random.nextBytes(salt);
            byte[] context = aad(address,clientId,pub).getBytes(StandardCharsets.UTF_8);
            aes = hkdf(shared,salt,context);
            var cipher = Cipher.getInstance("AES/GCM/NoPadding");
            cipher.init(Cipher.ENCRYPT_MODE,new SecretKeySpec(aes,"AES"),new GCMParameterSpec(128,nonce)); cipher.updateAAD(context);
            var hex = HexFormat.of();
            return Map.of("algorithm",ALGORITHM,"server_public_key",encodePublic(ephemeral.getPublic()),
                    "nonce",hex.formatHex(nonce),"salt",hex.formatHex(salt),"ciphertext",hex.formatHex(cipher.doFinal(key)));
        } catch (Exception e) { throw new RenException("设备身份加密失败"); }
        finally { Arrays.fill(key,(byte)0); if(shared!=null)Arrays.fill(shared,(byte)0); if(aes!=null)Arrays.fill(aes,(byte)0); }
    }
}

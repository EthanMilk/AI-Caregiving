package xiaozhi.modules.monitor;

import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.HexFormat;
import java.util.Map;
import java.util.Objects;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.jdbc.core.JdbcTemplate;

/** Admission for a protected S31 voice turn, independent of observation records. */
final class S31OwnerAttribution {
    private static final String DEVICE = xiaozhi.common.utils.S31DeviceScope.MAC;
    private static final String BINDING = "s31.voice.adult.020000000031";

    static boolean applies(Object mac) {
        return mac instanceof String value && DEVICE.replace(":", "").equalsIgnoreCase(value.replace(":", "").replace("-", ""));
    }

    record VerifiedTurn(boolean voiceprint, long version) {}

    private record Settings(boolean enabled, long version, String binding, String secret) {}

    static VerifiedTurn verify(JdbcTemplate db, Map<String,Object> body) {
        if (!(body.get("s31VoiceTurn") instanceof Map<?,?> proof)
                || !(body.get("content") instanceof String words) || words.isBlank() || words.length() > 2000
                || !(proof.get("expires") instanceof Number expiry)
                || !(proof.get("voiceprint") instanceof Boolean voiceprint)
                || !(proof.get("version") instanceof Number generation)) return null;
        String profile = Objects.toString(proof.get("profile"), "");
        String revision = Objects.toString(proof.get("revision"), "");
        String segment = Objects.toString(body.get("eventId"), "");
        String session = Objects.toString(body.get("sessionId"), "");
        String signature = Objects.toString(proof.get("signature"), "");
        long now = Instant.now().getEpochSecond(), end = expiry.longValue(), version = generation.longValue();
        if (!profile.matches("[a-f0-9]{32}") || !revision.matches("[a-f0-9]{64}")
                || !segment.matches("[a-f0-9]{32}") || !signature.matches("[a-f0-9]{64}")
                || session.isEmpty() || session.length()>80 || session.contains("\n")
                || version < 0 || end < now || end > now+30) return null;
        var matches = db.query("""
                SELECT p.voice_enabled, p.voice_state_version, b.param_value AS binding, s.param_value AS secret
                FROM ai_device d
                JOIN ai_device_credential k ON BINARY k.device_id=BINARY d.id AND BINARY k.mac=BINARY d.mac_address
                JOIN ai_agent_voice_print p ON BINARY p.agent_id=BINARY d.agent_id AND p.creator=d.user_id
                JOIN sys_params b ON b.param_code=?
                JOIN sys_params s ON s.param_code='server.secret'
                WHERE d.mac_address=? AND d.board='esp-vocat-s31'
                    AND BINARY p.id=BINARY ? AND BINARY SHA2(k.sealed_key,256)=BINARY ?
                """, (row, index) -> new Settings(row.getBoolean(1),row.getLong(2),row.getString(3),row.getString(4)),
                BINDING,DEVICE,profile,revision);
        if (matches.size()!=1) return null;
        var settings = matches.getFirst();
        if (settings.enabled()!=voiceprint || settings.version()!=version
                || settings.secret()==null || settings.secret().isBlank()) return null;
        try {
            var sha = MessageDigest.getInstance("SHA-256");
            var hex = HexFormat.of();
            String bound = hex.formatHex(sha.digest((profile+"\n"+revision).getBytes(StandardCharsets.UTF_8)));
            if (!("ADULT:"+bound).equals(settings.binding())) return null;
            String digest = hex.formatHex(sha.digest(words.getBytes(StandardCharsets.UTF_8)));
            String signed = String.join("\n", "s31-voice-turn-v2", DEVICE, session, segment, profile, revision,
                    Boolean.toString(voiceprint), Long.toString(version), digest, Long.toString(end));
            var hmac = Mac.getInstance("HmacSHA256");
            hmac.init(new SecretKeySpec(settings.secret().getBytes(StandardCharsets.UTF_8),"HmacSHA256"));
            return MessageDigest.isEqual(hex.parseHex(signature),hmac.doFinal(signed.getBytes(StandardCharsets.UTF_8)))
                    ? new VerifiedTurn(voiceprint,version) : null;
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("Speaker receipt verification unavailable", e);
        }
    }

    private S31OwnerAttribution() {}
}


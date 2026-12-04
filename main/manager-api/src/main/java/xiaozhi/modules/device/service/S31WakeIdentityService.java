package xiaozhi.modules.device.service;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import xiaozhi.modules.education.EducationCatalog;

/** Supplies the bound S31's wake name from the existing owner-managed pet profile. */
@Service
public class S31WakeIdentityService {
    static final String BINDING = """
            SELECT d.id, d.agent_id, d.user_id, c.id AS child_id, c.family_id, p.pet_name,
                SHA2(k.sealed_key, 256) AS revision, d.mac_address, d.app_version
            FROM ai_device d
            JOIN ai_agent a ON BINARY a.id = BINARY d.agent_id AND a.user_id = d.user_id
            JOIN sys_user u ON u.id = d.user_id AND u.status = 1
            JOIN ai_device_credential k ON BINARY k.device_id = BINARY d.id
                AND BINARY k.mac = BINARY d.mac_address
            JOIN ai_child_primary_device l ON BINARY l.agent_id = BINARY d.agent_id
                AND BINARY l.device_mac = BINARY d.mac_address
            JOIN ai_monitor_child c ON BINARY c.id = BINARY l.child_id
                AND BINARY c.agent_id = BINARY d.agent_id AND c.state <> 'DELETED'
            JOIN ai_monitor_member m ON BINARY m.family_id = BINARY c.family_id
                AND m.user_id = d.user_id AND m.role IN ('OWNER', 'GUARDIAN')
            JOIN ai_pet_profile p ON BINARY p.child_id = BINARY c.id AND p.enabled = TRUE
            WHERE d.board = 'esp-vocat-s31' AND d.app_version LIKE '2.7.59-setup.%' AND
            """;
    static final String VERIFIED_DEVICE = """
             BINARY d.mac_address = BINARY ? AND BINARY SHA2(k.sealed_key, 256) = BINARY ?
            """;

    private final JdbcTemplate db;
    private final DeviceAuthService auth;
    private final EducationCatalog catalog;

    public S31WakeIdentityService(JdbcTemplate db, DeviceAuthService auth, EducationCatalog catalog) {
        this.db = db;
        this.auth = auth;
        this.catalog = catalog;
    }

    private record BoundName(String name, String firmware) {}

    static boolean supportsWakeProfiles(String firmware) {
        return firmware != null && firmware.matches("2\\.7\\.59-setup\\.\\d{6}\\.wake[1-9]\\d*");
    }

    boolean isCurrentBoundDevice(String mac, String credential) {
        return mac != null && mac.matches("[0-9a-f]{2}(:[0-9a-f]{2}){5}")
                && credential != null && credential.matches("[0-9a-f]{64}") && auth.isCurrent(mac, credential);
    }

    String pronunciation(String name) {
        if (name == null || !name.matches("\\p{IsHan}{2,6}")) return null;
        List<String> parts = new ArrayList<>();
        for (int code : name.codePoints().toArray()) {
            List<String> readings = catalog.localCharacterPronunciation(Character.toString(code));
            if (readings.isEmpty()) return null;
            String syllable = EducationCatalog.asciiPinyin(readings.getFirst()).toLowerCase(Locale.ROOT);
            if (!syllable.matches("[a-z]{1,6}")) return null;
            parts.add(syllable);
        }
        return String.join(" ", parts);
    }

    public Map<String, String> companionProfile(String mac, String credential, String challenge,
                                                 Object applied, Object rejected) {
        if (!isCurrentBoundDevice(mac, credential)) return Map.of();
        List<BoundName> matches = db.query(BINDING + VERIFIED_DEVICE,
                (row, index) -> new BoundName(row.getString("pet_name"), row.getString("app_version")), mac, credential);
        if (matches.size() != 1 || !supportsWakeProfiles(matches.getFirst().firmware())) return Map.of();
        String name = matches.getFirst().name();
        String pinyin = pronunciation(name);
        if (pinyin == null) return Map.of();
        String revision = DeviceAuthService.sha256("s31-owner-wake-v1\n" + credential + "\n" + name + "\n" + pinyin)
                .substring(0, 32);
        if (revision.equals(applied) || revision.equals(rejected)) return Map.of();
        return signedProfile(mac, credential, challenge, revision, name, pinyin);
    }

    Map<String, String> signedProfile(String mac, String credential, String challenge, String revision,
                                      String name, String pinyin) {
        String proof = auth.companionWakeProof(mac, credential, challenge, revision, name, pinyin);
        return proof == null ? Map.of() : Map.of("revision", revision, "name", name, "pinyin", pinyin, "proof", proof);
    }
}

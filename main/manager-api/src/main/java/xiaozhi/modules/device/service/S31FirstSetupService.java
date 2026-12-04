package xiaozhi.modules.device.service;

import java.io.IOException;
import java.security.SecureRandom;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Pattern;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
@RequiredArgsConstructor
public class S31FirstSetupService {
    public static final int MAX_PCM_BYTES = 16000 * 2 * 6;
    static final int MIN_PCM_BYTES = 32000;
    private static final Pattern NAME = Pattern.compile(
            "(?=.*[A-Za-z0-9\\u3400-\\u4dbf\\u4e00-\\u9fff])[A-Za-z0-9\\u3400-\\u4dbf\\u4e00-\\u9fff -]{1,16}");
    private static final Pattern MAC = Pattern.compile("[0-9a-f]{2}(:[0-9a-f]{2}){5}");
    private static final Pattern ATTEMPT = Pattern.compile("[0-9a-f]{32}");
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final String SETUP = """
            SELECT d.id, d.mac_address, s.credential_revision, s.device_name, s.confirmed_at, s.enrolled_at,
              COALESCE(s.approved_until > UTC_TIMESTAMP(3), FALSE) AS approved,
              COALESCE(s.attempt_until > UTC_TIMESTAMP(3), FALSE) AS recording
            FROM ai_s31_first_setup s JOIN ai_device d
              ON s.device_id = d.id AND s.agent_id = d.agent_id AND s.owner_id = d.user_id
            WHERE d.board = 'esp-vocat-s31' AND
            """;

    private final JdbcTemplate db;
    private final DeviceAuthService auth;
    private final S31OwnerVoiceProvider provider;

    public record Status(String state, String name) {}
    public record Capture(String attempt, String digits) {}

    static boolean validName(String name) {
        return name != null && name.equals(name.trim()) && NAME.matcher(name).matches();
    }

    private static String macAddress(String mac) {
        if (mac == null) return null;
        String canonical = mac.toLowerCase(Locale.ROOT);
        return MAC.matcher(canonical).matches() ? canonical : null;
    }

    private static boolean flag(Map<String, Object> row, String key) {
        Object value = row.get(key);
        return Boolean.TRUE.equals(value) || value instanceof Number number && number.intValue() == 1;
    }

    private boolean isCurrent(String mac, String revision) {
        return mac != null && auth.isCurrent(mac, revision);
    }

    // Accept only a pending request from the already authenticated hardware.
    // Authorization and the display-name update belong to the linked account.
    public void stage(String address, String revision, String name) {
        String mac = macAddress(address);
        if (!validName(name) || !isCurrent(mac, revision)) return;
        db.update("""
                INSERT INTO ai_s31_first_setup (device_id, agent_id, owner_id, credential_revision, device_name)
                SELECT d.id, d.agent_id, d.user_id, ?, ?
                FROM ai_device d JOIN ai_device_credential c ON c.device_id = d.id AND c.mac = d.mac_address
                WHERE d.mac_address = ? AND d.board = 'esp-vocat-s31'
                  AND d.user_id IS NOT NULL AND d.agent_id IS NOT NULL AND d.agent_id <> ''
                  AND SHA2(c.sealed_key, 256) = ?
                  AND NOT EXISTS (SELECT 1 FROM ai_s31_first_setup s WHERE s.device_id = d.id)
                ON DUPLICATE KEY UPDATE device_id = ai_s31_first_setup.device_id
                """, revision, name, mac, revision);
    }

    public Status status(String id, Long owner) {
        return describe(ownerRow(id, owner, false));
    }

    private Map<String, Object> ownerRow(String id, Long owner, boolean lock) {
        if (owner == null) return null;
        var rows = db.queryForList(SETUP + " d.id = ? AND d.user_id = ?" + (lock ? " FOR UPDATE" : ""), id, owner);
        if (rows.size() != 1) return null;
        var row = rows.getFirst();
        return isCurrent((String) row.get("mac_address"), (String) row.get("credential_revision")) ? row : null;
    }

    private Status describe(Map<String, Object> row) {
        if (row == null) return new Status("unavailable", null);
        String state;
        if (row.get("enrolled_at") != null) state = "registered";
        else if (flag(row, "recording")) state = "recording";
        else if (flag(row, "approved")) state = "ready";
        else if (row.get("confirmed_at") == null) state = "awaiting_owner";
        else state = provider.configured() ? "needs_approval" : "provider_unavailable";
        return new Status(state, (String) row.get("device_name"));
    }

    @Transactional
    public Status approve(String id, Long owner) {
        var row = ownerRow(id, owner, true);
        var status = describe(row);
        if (row == null || List.of("registered", "recording", "ready").contains(status.state())) return status;
        if (row.get("confirmed_at") == null) {
            db.update("UPDATE ai_device SET alias = ? WHERE id = ? AND user_id = ?", status.name(), id, owner);
        }
        boolean available = provider.configured();
        db.update("""
                UPDATE ai_s31_first_setup SET confirmed_at = COALESCE(confirmed_at, UTC_TIMESTAMP(3)),
                   approved_until = IF(?, TIMESTAMPADD(MINUTE, 5, UTC_TIMESTAMP(3)), NULL)
                WHERE device_id = ?
                """, available, id);
        return new Status(available ? "ready" : "provider_unavailable", status.name());
    }

    public boolean ready(String deviceId) {
        try {
            return Boolean.TRUE.equals(db.queryForObject("""
                    SELECT EXISTS (SELECT 1 FROM ai_s31_first_setup s JOIN ai_device d
                      ON s.device_id = d.id AND s.agent_id = d.agent_id AND s.owner_id = d.user_id
                      WHERE d.id = ? AND s.approved_until > UTC_TIMESTAMP(3) AND s.enrolled_at IS NULL)
                    """, Boolean.class, deviceId));
        } catch (org.springframework.dao.DataAccessException unavailable) {
            // A missing setup store must not interrupt ordinary speech.
            return false;
        }
    }

    @Transactional
    public Capture claim(String address, String revision) {
        String mac = macAddress(address);
        if (!isCurrent(mac, revision) || !provider.configured()) return null;
        var rows = db.queryForList(SETUP + " d.mac_address = ? AND s.credential_revision = ? FOR UPDATE", mac, revision);
        if (rows.size() != 1) return null;
        var row = rows.getFirst();
        if (!flag(row, "approved") || flag(row, "recording") || row.get("enrolled_at") != null) return null;
        String attempt = UUID.randomUUID().toString().replace("-", "");
        db.update("""
                UPDATE ai_s31_first_setup SET approved_until = NULL, attempt_id = ?,
                  attempt_until = TIMESTAMPADD(SECOND, 150, UTC_TIMESTAMP(3)), processing = FALSE WHERE device_id = ?
                """, attempt, row.get("id"));
        return new Capture(attempt, String.format(Locale.ROOT, "%04d", RANDOM.nextInt(10000)));
    }

    public boolean accept(String address, String revision, String attempt, byte[] pcm) {
        String mac = macAddress(address);
        if (!isCurrent(mac, revision) || attempt == null || !ATTEMPT.matcher(attempt).matches()
                || pcm.length < MIN_PCM_BYTES || pcm.length > MAX_PCM_BYTES || pcm.length % 2 != 0) return false;
        String active = """
                 FROM ai_s31_first_setup s JOIN ai_device d ON
                    d.id = s.device_id AND d.user_id = s.owner_id AND d.agent_id = s.agent_id
                 WHERE d.mac_address = ? AND s.credential_revision = ? AND s.attempt_id = ?
                   AND s.attempt_until > UTC_TIMESTAMP(3) AND s.enrolled_at IS NULL
                """;
        var ids = db.queryForList("SELECT s.device_id" + active, String.class, mac, revision, attempt);
        if (ids.size() != 1) return false;
        String id = ids.getFirst();
        if (db.update("""
                UPDATE ai_s31_first_setup SET processing = TRUE WHERE device_id = ? AND attempt_id = ?
                  AND processing = FALSE AND attempt_until > UTC_TIMESTAMP(3) AND enrolled_at IS NULL
                """, id, attempt) != 1) return false;
        boolean committed = false;
        boolean commitWasSent = false;
        try {
            if (!provider.register(attempt, pcm) || !isCurrent(mac, revision)) return false;
            commitWasSent = true;
            committed = db.update("""
                    UPDATE ai_s31_first_setup s JOIN ai_device d ON
                        d.id = s.device_id AND d.user_id = s.owner_id AND d.agent_id = s.agent_id
                    SET s.speaker_id = ?, s.enrolled_at = UTC_TIMESTAMP(3), s.attempt_until = NULL, s.attempt_id = NULL,
                        s.processing = FALSE
                    WHERE s.device_id = ? AND d.mac_address = ? AND s.credential_revision = ? AND s.attempt_id = ?
                      AND s.processing = TRUE AND s.attempt_until > UTC_TIMESTAMP(3) AND s.enrolled_at IS NULL
                    """, attempt, id, mac, revision, attempt) == 1;
            return committed;
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            return false;
        } catch (IOException unavailable) {
            return false;
        } finally {
            if (!committed && !(commitWasSent && enrollmentMayHaveCommitted(id, attempt))) {
                db.update("""
                        UPDATE ai_s31_first_setup SET attempt_id = NULL, attempt_until = NULL, processing = FALSE
                        WHERE device_id = ? AND attempt_id = ? AND enrolled_at IS NULL
                        """, id, attempt);
                provider.discard(attempt);
            }
        }
    }

    private boolean enrollmentMayHaveCommitted(String id, String attempt) {
        try {
            return Boolean.TRUE.equals(db.queryForObject("""
                    SELECT EXISTS (SELECT 1 FROM ai_s31_first_setup WHERE device_id = ? AND speaker_id = ?)
                    """, Boolean.class, id, attempt));
        } catch (org.springframework.dao.DataAccessException unavailable) {
            // Never delete an enrollment if the acknowledgement was lost.
            return true;
        }
    }

    public void cancel(String address, String revision, String attempt) {
        String mac = macAddress(address);
        if (!isCurrent(mac, revision) || attempt == null || !ATTEMPT.matcher(attempt).matches()) return;
        db.update("""
                UPDATE ai_s31_first_setup s JOIN ai_device d ON
                    d.id = s.device_id AND d.user_id = s.owner_id AND d.agent_id = s.agent_id
                SET s.attempt_id = NULL, s.attempt_until = NULL
                WHERE d.mac_address = ? AND s.credential_revision = ? AND s.attempt_id = ?
                  AND s.processing = FALSE AND s.enrolled_at IS NULL
                """, mac, revision, attempt);
    }
}

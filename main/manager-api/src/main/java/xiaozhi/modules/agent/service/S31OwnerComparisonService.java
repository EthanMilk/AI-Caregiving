package xiaozhi.modules.agent.service;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.LocalDateTime;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.Set;
import java.util.Map;
import java.util.regex.Pattern;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import xiaozhi.common.exception.RenException;

@Service
public class S31OwnerComparisonService {
    private static final double DEFAULT_THRESHOLD = 0.50;
    private static final double PREVIOUS_THRESHOLD = 0.60;
    private static final double DEVICE_THRESHOLD = 0.10;
    private static final String DEVICE_MAC = xiaozhi.common.utils.S31DeviceScope.MAC;
    private static final Pattern ID = Pattern.compile("[0-9a-f]{32}");
    private static final Pattern REVISION = Pattern.compile("[0-9a-f]{64}");
    private static final Pattern MAC = Pattern.compile("[0-9a-f]{2}(:[0-9a-f]{2}){5}");
    private static final Set<String> UNSCORED = Set.of(
            "NO_SPEECH", "INVALID_SAMPLE", "PROVIDER_TIMEOUT", "PROVIDER_ERROR", "ACCESS_DENIED");

    private static final String ENROLLED_S31 = """
            SELECT d.id AS device_id, d.agent_id, d.user_id AS owner_id, d.mac_address,
                   SHA2(k.sealed_key, 256) AS revision, v.id AS speaker_id
            FROM ai_device d
            JOIN ai_device_credential k ON BINARY k.device_id = BINARY d.id
               AND BINARY k.mac = BINARY d.mac_address
            JOIN ai_agent_voice_print v ON BINARY v.agent_id = BINARY d.agent_id
               AND v.creator = d.user_id
               AND ((d.mac_address = '__S31_DEPLOYMENT_DEVICE__' AND EXISTS (
                   SELECT 1 FROM sys_params p WHERE p.param_code = 's31.voice.adult.__S31_DEPLOYMENT_COMPACT__'
                   AND BINARY p.param_value = BINARY CONCAT('ADULT:', SHA2(CONCAT(v.id, CHAR(10), SHA2(k.sealed_key,256)),256))))
                OR (d.mac_address <> '__S31_DEPLOYMENT_DEVICE__' AND BINARY v.source_name = BINARY '主人'))
            WHERE d.board = 'esp-vocat-s31' AND
            """.replace("__S31_DEPLOYMENT_DEVICE__", DEVICE_MAC)
            .replace("__S31_DEPLOYMENT_COMPACT__", DEVICE_MAC.replace(":", ""));
    private static final String READ_RECORD = """
            SELECT request_id, score, decision_threshold, requested_at, completed_at, audio IS NOT NULL AS playable,
                   CASE WHEN state IN ('WAITING', 'CAPTURING') AND expires_at <= UTC_TIMESTAMP(3)
                        THEN 'EXPIRED' ELSE state END AS state
            FROM ai_s31_owner_comparison
            """;

    public record Request(String requestId) {}
    public record Subject(String mac, String revision, String speakerId) {}
    public record Availability(String speakerId, boolean enabled, long version) {}
    public record Completion(String mac, String revision, String speakerId, String requestId, String outcome,
                             Double score, byte[] audio, Double threshold) {}
    public record Comparison(String requestId, String state, Double score, double threshold, Instant requestedAt,
                             Instant completedAt, boolean playable) {}
    private record Binding(String device, String agent, long owner, String revision, String speaker, String mac) {
        double threshold() {
            return DEVICE_MAC.equalsIgnoreCase(mac) ? DEVICE_THRESHOLD : DEFAULT_THRESHOLD;
        }
    }

    private final JdbcTemplate database;

    public S31OwnerComparisonService(JdbcTemplate database) {
        this.database = database;
    }

    @Transactional
    public Comparison start(long owner, String agent, String requestId) {
        require(ID, requestId);
        var rows = database.queryForList("SELECT id FROM ai_agent WHERE BINARY id = BINARY ? AND user_id = ? FOR UPDATE",
                String.class, agent, owner);
        if (rows.size() != 1) throw new RenException("找不到当前账号的智能体");
        Comparison duplicate = read(owner, agent, requestId);
        if (duplicate != null) return duplicate;

        var devices = devicesFor(owner, agent);
        if (devices.size() != 1) throw new RenException("需要绑定一台已登记主人声纹的 S31");
        Binding device = devices.getFirst();
        Availability availability = readAvailability(device);
        if (availability == null || !availability.enabled()) throw new RenException("这条主人声纹已停用");
        Comparison active = database.query(READ_RECORD + """
                WHERE owner_id = ? AND agent_id = ? AND device_id = ? AND
                      state IN ('WAITING', 'CAPTURING') AND expires_at > UTC_TIMESTAMP(3)
                ORDER BY requested_at DESC LIMIT 1
                """, S31OwnerComparisonService::record, owner, agent, device.device())
                .stream().findFirst().orElse(null);
        if (active != null) return active;

        database.update("""
                INSERT INTO ai_s31_owner_comparison
                (request_id, owner_id, agent_id, device_id, credential_revision, speaker_id,
                 state, requested_at, expires_at, decision_threshold)
                VALUES (?, ?, ?, ?, ?, ?, 'WAITING', UTC_TIMESTAMP(3), TIMESTAMPADD(SECOND, 120, UTC_TIMESTAMP(3)), ?)
                """, requestId, owner, agent, device.device(), device.revision(), device.speaker(), device.threshold());
        return read(owner, agent, requestId);
    }

    private java.util.List<Binding> devicesFor(long owner, String agent) {
        return database.query(ENROLLED_S31 + "BINARY d.agent_id = BINARY ? AND d.user_id = ?",
                S31OwnerComparisonService::binding, agent, owner);
    }

    public String boundAdultProfile(String agent) {
        var rows = database.query(ENROLLED_S31 + "d.mac_address=? AND BINARY d.agent_id=BINARY ?",
                S31OwnerComparisonService::binding, DEVICE_MAC, agent);
        return rows.size()==1 ? rows.getFirst().speaker() : null;
    }

    private Availability readAvailability(Binding binding) {
        if (binding == null) return null;
        return database.query("""
                SELECT id,voice_enabled,voice_state_version FROM ai_agent_voice_print
                WHERE id=? AND agent_id=? AND creator=?
                """, S31OwnerComparisonService::availabilityRow,
                binding.speaker(), binding.agent(), binding.owner()).stream().findFirst().orElse(null);
    }

    private static Availability availabilityRow(ResultSet row, int index) throws SQLException {
        return new Availability(row.getString(1), row.getBoolean(2), row.getLong(3));
    }

    public Availability availability(long account, String agent) {
        var bindings = devicesFor(account, agent);
        if (bindings.size() != 1 || !DEVICE_MAC.equalsIgnoreCase(bindings.getFirst().mac())) return null;
        return readAvailability(bindings.getFirst());
    }

    public Availability signedAvailability(Subject subject) {
        return readAvailability(signedDevice(subject));
    }

    public boolean profileEnabled(String profile) {
        return Boolean.TRUE.equals(database.queryForObject(
                "SELECT voice_enabled FROM ai_agent_voice_print WHERE id=?", Boolean.class, profile));
    }

    @Transactional
    public Availability setAvailability(long account, String agent, String speaker, boolean enabled, long version) {
        require(ID, speaker);
        var owners = database.queryForList("SELECT id FROM ai_agent WHERE id=? AND user_id=? FOR UPDATE",
                String.class, agent, account);
        if (owners.size() != 1) throw new RenException("找不到当前账号的智能体");
        Availability current = availability(account, agent);
        if (current == null || !current.speakerId().equals(speaker)) throw new RenException("找不到这条主人声纹");
        if (current.enabled() == enabled) return current;
        int changed = database.update("""
                UPDATE ai_agent_voice_print SET voice_enabled=?,voice_state_version=voice_state_version+1
                WHERE id=? AND agent_id=? AND creator=? AND voice_state_version=?
                """, enabled, speaker, agent, account, version);
        if (changed != 1) throw new RenException("声纹状态已更新，请刷新后重试");
        if (!enabled) {
            database.update("""
                    UPDATE ai_s31_owner_comparison SET state='EXPIRED', expires_at=UTC_TIMESTAMP(3)
                    WHERE agent_id=? AND owner_id=? AND speaker_id=? AND state IN ('WAITING','CAPTURING')
                    """, agent, account, speaker);
        }
        return new Availability(speaker, enabled, current.version()+1);
    }

    public java.util.List<java.util.Map<String,Object>> recent(long account, String agent) {
        var devices = devicesFor(account, agent);
        if (devices.size()!=1 || !DEVICE_MAC.equals(devices.getFirst().mac())) return java.util.List.of();
        return database.queryForList("""
            SELECT g.occurred_at AS atMs, JSON_UNQUOTE(JSON_EXTRACT(g.body_json,'$.turnId')) AS segment,
                   CASE WHEN g.id=v.id AND JSON_UNQUOTE(JSON_EXTRACT(v.body_json,'$.outcome'))='MATCH' THEN 'HISTORIC_MATCH'
                        ELSE JSON_UNQUOTE(JSON_EXTRACT(v.body_json,'$.outcome')) END AS voiceDecision,
                   JSON_UNQUOTE(JSON_EXTRACT(i.body_json,'$.outcome')) AS wordsDecision,
                   JSON_UNQUOTE(JSON_EXTRACT(x.body_json,'$.outcome')) AS exitReason,
                   JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.replyKind')) AS replyKind,
                   JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.outcome')) AS delivery,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(b.body_json,'$.durations.deviceWriteMs')) AS UNSIGNED) AS boardMs,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(g.body_json,'$.durations.captureVersion')) AS SIGNED) AS captureVersion,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(v.body_json,'$.durations.thresholdMilli')) AS SIGNED) AS thresholdMilli,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(v.body_json,'$.durations.scoreMilli')) AS SIGNED) AS scoreMilli,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(v.body_json,'$.durations.voicedMs')) AS SIGNED) AS voicedMs,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(v.body_json,'$.durations.comparedMs')) AS SIGNED) AS comparedMs,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(v.body_json,'$.durations.rms')) AS SIGNED) AS rms,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(v.body_json,'$.durations.peak')) AS SIGNED) AS peak,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(v.body_json,'$.durations.clipped')) AS SIGNED) AS clipped,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(v.body_json,'$.durations.windowStartMs')) AS SIGNED) AS windowStartMs,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(v.body_json,'$.durations.windowScoreMilli')) AS SIGNED) AS windowScoreMilli,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(v.body_json,'$.durations.windowMarginMilli')) AS SIGNED) AS windowMarginMilli,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(v.body_json,'$.durations.challengeMs')) AS SIGNED) AS challengeMs,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(a.body_json,'$.durations.cloudMs')) AS SIGNED) AS cloudMs,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(a.body_json,'$.durations.attempts')) AS SIGNED) AS attempts,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(c.body_json,'$.durations.cueMs')) AS SIGNED) AS cueMs,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.durations.inputReviewMs')) AS SIGNED) AS inputReviewMs,
                   CAST(JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.durations.outputReviewMs')) AS SIGNED) AS outputReviewMs
            FROM ai_device_diagnostic_event g
            LEFT JOIN ai_device_diagnostic_event v ON v.id=CONCAT(JSON_UNQUOTE(JSON_EXTRACT(g.body_json,'$.turnId')),'-2') AND v.mac=g.mac AND v.connection_id=g.connection_id AND v.kind='OWNER'
            LEFT JOIN ai_device_diagnostic_event i ON i.id=CONCAT(JSON_UNQUOTE(JSON_EXTRACT(g.body_json,'$.turnId')),'-3') AND i.mac=g.mac AND i.connection_id=g.connection_id AND i.kind='OWNER'
            LEFT JOIN ai_device_diagnostic_event x ON x.id=CONCAT(JSON_UNQUOTE(JSON_EXTRACT(g.body_json,'$.turnId')),'-5') AND x.mac=g.mac AND x.connection_id=g.connection_id AND x.kind='OWNER'
            LEFT JOIN ai_device_diagnostic_event c ON c.id=CONCAT(JSON_UNQUOTE(JSON_EXTRACT(g.body_json,'$.turnId')),'-6') AND c.mac=g.mac AND c.connection_id=g.connection_id AND c.kind='OWNER'
            LEFT JOIN ai_device_diagnostic_event a ON a.id=CONCAT(JSON_UNQUOTE(JSON_EXTRACT(g.body_json,'$.turnId')),'-7') AND a.mac=g.mac AND a.connection_id=g.connection_id AND a.kind='OWNER'
            LEFT JOIN ai_device_diagnostic_event t ON t.id=JSON_UNQUOTE(JSON_EXTRACT(g.body_json,'$.turnId')) AND t.mac=g.mac AND t.connection_id=g.connection_id AND t.kind='TURN'
            LEFT JOIN ai_device_diagnostic_event b ON b.id=CONCAT(JSON_UNQUOTE(JSON_EXTRACT(g.body_json,'$.turnId')),'-1') AND b.mac=g.mac AND b.connection_id=g.connection_id AND b.kind='PLAYBACK'
            WHERE g.mac=? AND g.kind='OWNER' AND g.occurred_at>=?
              AND (JSON_UNQUOTE(JSON_EXTRACT(g.body_json,'$.source'))='CAPTURE'
                   OR (JSON_UNQUOTE(JSON_EXTRACT(g.body_json,'$.source'))='VOICE' AND NOT EXISTS
                        (SELECT 1 FROM ai_device_diagnostic_event h WHERE h.id=CONCAT(JSON_UNQUOTE(JSON_EXTRACT(g.body_json,'$.turnId')),'-4')
                         AND h.mac=g.mac AND h.connection_id=g.connection_id AND h.kind='OWNER')))
            AND EXISTS (SELECT 1 FROM ai_device_diagnostic_event v WHERE v.kind='VOICE_CONFIG'
                AND v.mac=g.mac AND v.connection_id=g.connection_id AND JSON_UNQUOTE(JSON_EXTRACT(v.body_json,'$.agentId'))=?)
            ORDER BY g.occurred_at DESC LIMIT 12
            """,DEVICE_MAC,System.currentTimeMillis()-7L*86400000,agent);
    }

    public Double currentThreshold(long owner, String agent) {
        var devices = devicesFor(owner, agent);
        return devices.size() == 1 ? devices.getFirst().threshold() : null;
    }

    /** Override the agent's generic roster only in this enrolled device's response. */
    @SuppressWarnings("unchecked")
    public static void applyDeviceThreshold(String mac, Map<String,Object> models) {
        if (DEVICE_MAC.equalsIgnoreCase(mac) && models.get("voiceprint") instanceof Map<?,?> voiceprint
                && voiceprint.get("ownerProfileId") instanceof String profile && ID.matcher(profile).matches()) {
            var deviceVoiceprint = new java.util.HashMap<>((Map<String,Object>) voiceprint);
            deviceVoiceprint.put("similarity_threshold", DEVICE_THRESHOLD);
            models.put("voiceprint", deviceVoiceprint);
        }
    }

    public Comparison read(long owner, String agent, String requestId) {
        if (requestId != null) require(ID, requestId);
        String selector = requestId == null ? " ORDER BY requested_at DESC, request_id DESC LIMIT 1"
                : " AND request_id = ?";
        Object[] args = requestId == null ? new Object[]{owner, agent} : new Object[]{owner, agent, requestId};
        return database.query(READ_RECORD + " WHERE owner_id = ? AND agent_id = ?" + selector,
                S31OwnerComparisonService::record, args).stream().findFirst().orElse(null);
    }

    public byte[] audio(long owner, String agent, String requestId) {
        require(ID, requestId);
        return database.query("""
                SELECT audio FROM ai_s31_owner_comparison
                WHERE owner_id = ? AND agent_id = ? AND request_id = ? AND audio IS NOT NULL
                """, (row, unused) -> row.getBytes("audio"), owner, agent, requestId)
                .stream().findFirst().orElse(null);
    }

    public String claim(Subject subject) {
        Binding device = signedDevice(subject);
        if (device == null) return null;
        Availability availability = readAvailability(device);
        if (availability == null || !availability.enabled()) return null;
        String request = database.queryForList("""
                SELECT request_id FROM ai_s31_owner_comparison
                WHERE owner_id = ? AND agent_id = ? AND device_id = ? AND credential_revision = ? AND speaker_id = ?
                  AND state = 'WAITING' AND expires_at > UTC_TIMESTAMP(3)
                ORDER BY requested_at DESC LIMIT 1
                """, String.class, device.owner(), device.agent(), device.device(), device.revision(), device.speaker())
                .stream().findFirst().orElse(null);
        if (request == null) return null;
        int changed = database.update("""
                UPDATE ai_s31_owner_comparison SET state = 'CAPTURING',
                    expires_at = TIMESTAMPADD(SECOND, 70, UTC_TIMESTAMP(3))
                WHERE request_id = ? AND state = 'WAITING' AND expires_at > UTC_TIMESTAMP(3)
                """, request);
        return changed == 1 ? request : null;
    }

    public boolean complete(Completion take) {
        require(ID, take.requestId());
        Binding device = signedDevice(new Subject(take.mac(), take.revision(), take.speakerId()));
        if (device == null) return false;
        Availability availability = readAvailability(device);
        if (availability == null || !availability.enabled()) return false;
        double threshold = take.threshold() == null ? PREVIOUS_THRESHOLD : take.threshold();
        if (!Double.isFinite(threshold) || threshold < 0 || threshold > 1
                || !validOutcome(take.outcome(), take.score(), threshold) || !validWav(take.audio())) {
            throw new RenException("声纹比对记录格式不正确");
        }
        return database.update("""
                UPDATE ai_s31_owner_comparison SET state = ?, score = ?, audio = ?,
                    completed_at = UTC_TIMESTAMP(3)
                WHERE request_id = ? AND owner_id = ? AND agent_id = ? AND device_id = ?
                  AND credential_revision = ? AND speaker_id = ?
                  AND decision_threshold = ? AND state = 'CAPTURING' AND expires_at > UTC_TIMESTAMP(3)
                """, take.outcome(), take.score(), take.audio(), take.requestId(), device.owner(),
                device.agent(), device.device(), device.revision(), device.speaker(), threshold) == 1;
    }

    private Binding signedDevice(Subject subject) {
        require(MAC, subject.mac());
        require(REVISION, subject.revision());
        require(ID, subject.speakerId());
        var rows = database.query(ENROLLED_S31 + """
                BINARY d.mac_address = BINARY ? AND BINARY SHA2(k.sealed_key, 256) = BINARY ?
                AND BINARY v.id = BINARY ?
                """, S31OwnerComparisonService::binding, subject.mac(), subject.revision(), subject.speakerId());
        return rows.size() == 1 ? rows.getFirst() : null;
    }

    private static boolean validOutcome(String state, Double score, double threshold) {
        if (state == null) return false;
        if (UNSCORED.contains(state)) return score == null;
        if (score == null || !Double.isFinite(score) || score < -1 || score > 1) return false;
        if (Set.of("SPEAKER","SPEAKER_CHANGE","PLAYBACK_OR_UNCERTAIN").contains(state)) return true;
        return score >= threshold ? state.equals("MATCH") : state.equals("NO_MATCH");
    }

    private static boolean validWav(byte[] wav) {
        if (wav == null || wav.length < 32_044 || wav.length > 384_044 || (wav.length & 1) != 0) return false;
        ByteBuffer h = ByteBuffer.wrap(wav).order(ByteOrder.LITTLE_ENDIAN);
        return h.getInt(0) == 0x46464952 && h.getInt(4) == wav.length - 8
                && h.getInt(8) == 0x45564157 && h.getInt(12) == 0x20746D66 && h.getInt(16) == 16
                && h.getShort(20) == 1 && h.getShort(22) == 1 && h.getInt(24) == 16000
                && h.getInt(28) == 32000 && h.getShort(32) == 2 && h.getShort(34) == 16
                && h.getInt(36) == 0x61746164 && h.getInt(40) == wav.length - 44;
    }

    private static void require(Pattern pattern, String value) {
        if (value == null || !pattern.matcher(value).matches()) {
            throw new RenException("声纹比对参数无效");
        }
    }

    private static Binding binding(ResultSet row, int index) throws SQLException {
        return new Binding(row.getString("device_id"), row.getString("agent_id"), row.getLong("owner_id"),
                row.getString("revision"), row.getString("speaker_id"), row.getString("mac_address"));
    }

    private static Instant utc(ResultSet row, String name) throws SQLException {
        LocalDateTime time = row.getObject(name, LocalDateTime.class);
        return time == null ? null : time.toInstant(ZoneOffset.UTC);
    }

    private static Comparison record(ResultSet row, int index) throws SQLException {
        return new Comparison(row.getString("request_id"), row.getString("state"), row.getObject("score", Double.class),
                row.getDouble("decision_threshold"), utc(row, "requested_at"), utc(row, "completed_at"),
                row.getBoolean("playable"));
    }
}

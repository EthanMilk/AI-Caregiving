package xiaozhi.modules.device.service;

import com.fasterxml.jackson.annotation.JsonInclude;
import java.io.IOException;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import xiaozhi.common.exception.RenException;
import xiaozhi.modules.pet.PetPolicy;

@Service
public class S31InitializationService {
    public static final int SAMPLE_BYTES = 16000 * 2 * 5;
    private static final int MIN_SAMPLE_BYTES = 16000 * 2;
    private static final Logger LOG = LoggerFactory.getLogger(S31InitializationService.class);
    private static final Set<String> CANCEL_REASONS = Set.of("read_not_heard", "read_prompt_unmatched",
            "read_interrupted", "read_service_unavailable", "display_unavailable", "voice_unavailable");

    private final JdbcTemplate db;
    private final S31InitializationVoiceCheck voice;
    private final S31WakeIdentityService wakeProfiles;

    public S31InitializationService(JdbcTemplate db, S31InitializationVoiceCheck voice,
                                    S31WakeIdentityService wakeProfiles) {
        this.db = db;
        this.voice = voice;
        this.wakeProfiles = wakeProfiles;
    }

    public record Status(String state, String name, Double similarity,
                         @JsonInclude(JsonInclude.Include.NON_NULL) String retryReason,
                         @JsonInclude(JsonInclude.Include.NON_NULL) String wakeStatus) {
        public Status(String state, String name, Double similarity) {
            this(state, name, similarity, null, null);
        }
    }
    public record Take(String attempt, String petName) {}
    public record Display(String cardId, int cardRevision, int presentedRevision, int lcdFlushCount,
                          String petName) {}

    private record Binding(String device, String agent, long owner, String child, String family,
                           String petName, String revision, String mac, boolean wakeProfiles) {
        private static Binding read(ResultSet row, int unused) throws SQLException {
            return new Binding(row.getString("id"), row.getString("agent_id"), row.getLong("user_id"),
                    row.getString("child_id"), row.getString("family_id"), row.getString("pet_name"),
                    row.getString("revision"), row.getString("mac_address"),
                    S31WakeIdentityService.supportsWakeProfiles(row.getString("app_version")));
        }
    }

    private record Run(String state, String attempt, String speaker, boolean active, Double score, String retryReason,
                       String wakePinyin, String wakeRevision, String wakeReceipt) {
        String wakeStatus() {
            if (wakeRevision == null) return "required";
            if (wakeRevision.equals(wakeReceipt)) return "applied";
            return "rejected".equals(wakeReceipt) ? "rejected" : "pending";
        }
    }

    private Binding owner(String id, Long user, boolean lock) {
        if (user == null) return null;
        var rows = db.query(S31WakeIdentityService.BINDING + " BINARY d.id = BINARY ? AND d.user_id = ?"
                + (lock ? " FOR UPDATE" : ""), Binding::read, id, user);
        return rows.size() == 1 ? rows.getFirst() : null;
    }

    private Binding board(String mac, String revision, boolean lock) {
        if (!wakeProfiles.isCurrentBoundDevice(mac, revision)) {
            return null;
        }
        var rows = db.query(S31WakeIdentityService.BINDING + S31WakeIdentityService.VERIFIED_DEVICE
                + (lock ? " FOR UPDATE" : ""), Binding::read, mac, revision);
        return rows.size() == 1 ? rows.getFirst() : null;
    }

    private static Binding requireOwner(Binding binding) {
        if (binding == null) throw new RenException("当前账号没有可初始化的 S31 主设备或宠物档案");
        return binding;
    }

    private Run run(Binding b) {
        var rows = db.query("""
                SELECT state, attempt_id, speaker_id, similarity, retry_reason, wake_pinyin, wake_revision, wake_receipt,
                    COALESCE(expires_at > UTC_TIMESTAMP(3), FALSE) AS active
                FROM ai_s31_initialization
                WHERE device_id=? AND agent_id=? AND owner_id=? AND child_id=?
                  AND credential_revision=? AND BINARY pet_name=BINARY ?
                """, (row, unused) -> new Run(row.getString("state"), row.getString("attempt_id"),
                row.getString("speaker_id"), row.getBoolean("active"), row.getObject("similarity") == null
                        ? null : row.getDouble("similarity"), row.getString("retry_reason"),
                row.getString("wake_pinyin"), row.getString("wake_revision"), row.getString("wake_receipt")),
                b.device, b.agent, b.owner, b.child, b.revision, b.petName);
        return rows.size() == 1 ? rows.getFirst() : null;
    }

    private Status state(Binding binding, Run row) {
        if (row == null) return new Status("name_required", binding.petName, null, null,
                binding.wakeProfiles ? "required" : null);
        String state = switch (row.state) {
            case "armed", "claimed", "reading", "comparing" -> row.active ? row.state : "retry";
            default -> row.state;
        };
        String reason = "retry".equals(state) ? ("retry".equals(row.state) ? row.retryReason : "expired") : null;
        return new Status(state, binding.petName, "complete".equals(state) ? row.score : null, reason,
                binding.wakeProfiles ? row.wakeStatus() : null);
    }

    public Status status(String id, Long user) {
        Binding binding = owner(id, user, false);
        return binding == null ? new Status("unavailable", null, null) : state(binding, run(binding));
    }

    @Transactional
    public Status name(String id, Long user, String requestedName) {
        Binding b = requireOwner(owner(id, user, true));
        String name = PetPolicy.name(requestedName);
        Run previous = run(b);
        if (previous != null && previous.active) return state(b, previous);
        String pinyin = b.wakeProfiles ? wakeProfiles.pronunciation(name) : null;
        if (b.wakeProfiles && pinyin == null) throw new RenException("请选 2 到 6 个支持普通话唤醒的汉字作为宠物名");
        String wakeRevision = pinyin == null ? null : nonce();
        if (!name.equals(b.petName)) {
            db.update("UPDATE ai_pet_profile SET pet_name=?, revision=revision+1, updated_at=CURRENT_TIMESTAMP(3) WHERE child_id=?",
                    name, b.child);
            db.update("INSERT INTO ai_monitor_audit(id,family_id,actor_id,action,object_id) VALUES(?,?,?,?,?)",
                    nonce(), b.family, b.owner, "PET_SETTINGS", b.child);
        }
        db.update("""
                INSERT INTO ai_s31_initialization(device_id,agent_id,owner_id,child_id,credential_revision,pet_name,state,
                    wake_pinyin,wake_revision)
                VALUES(?,?,?,?,?,?,'named',?,?)
                ON DUPLICATE KEY UPDATE agent_id=VALUES(agent_id),owner_id=VALUES(owner_id),
                    child_id=VALUES(child_id),credential_revision=VALUES(credential_revision),pet_name=VALUES(pet_name),
                    state='named',attempt_id=NULL,speaker_id=NULL,expires_at=NULL,similarity=NULL,retry_reason=NULL,
                    wake_pinyin=VALUES(wake_pinyin),wake_revision=VALUES(wake_revision),wake_receipt=NULL
                """, b.device, b.agent, b.owner, b.child, b.revision, name, pinyin, wakeRevision);
        return new Status("named", name, null, null, wakeRevision == null ? null : "pending");
    }

    /** An existing setup reservation owns its revision until the pet name changes. */
    public Optional<Map<String, String>> companionWakeProfile(String mac, String credential, String challenge,
                                                              Object applied, Object rejected) {
        Binding b = board(mac, credential, false);
        if (b == null || !b.wakeProfiles) return Optional.empty();
        Run row = run(b);
        if (row == null || row.wakeRevision == null || row.wakePinyin == null) return Optional.empty();
        String receipt = row.wakeRevision.equals(applied) ? row.wakeRevision
                : row.wakeRevision.equals(rejected) ? "rejected" : null;
        if (!java.util.Objects.equals(row.wakeReceipt, receipt)) {
            db.update("""
                    UPDATE ai_s31_initialization SET wake_receipt=? WHERE device_id=? AND credential_revision=?
                        AND wake_revision=? AND BINARY pet_name=BINARY ?
                    """, receipt, b.device, b.revision, row.wakeRevision, b.petName);
        }
        if (receipt != null) return Optional.of(Map.of());
        return Optional.of(wakeProfiles.signedProfile(mac, credential, challenge, row.wakeRevision, b.petName, row.wakePinyin));
    }

    @Transactional
    public Status arm(String id, Long user) {
        Binding b = requireOwner(owner(id, user, true));
        Run row = run(b);
        if (row == null || row.active || row.state.equals("complete")) return state(b, row);
        if (b.wakeProfiles && !row.wakeStatus().equals("applied")) return state(b, row);
        List<String> speakers = db.queryForList("""
                SELECT id FROM ai_agent_voice_print
                WHERE BINARY agent_id=BINARY ? AND creator=? AND BINARY source_name=BINARY '主人'
                """, String.class, b.agent, b.owner);
        if (speakers.size() != 1 || !speakers.getFirst().matches("[0-9a-f]{32}")) {
            return new Status("owner_unavailable", b.petName, null, null, b.wakeProfiles ? "applied" : null);
        }
        if (!voice.configured()) return new Status("service_unavailable", b.petName, null, null,
                b.wakeProfiles ? "applied" : null);
        db.update("""
                UPDATE ai_s31_initialization SET state='armed',attempt_id=?,speaker_id=?,
                    expires_at=TIMESTAMPADD(SECOND,90,UTC_TIMESTAMP(3)),similarity=NULL,retry_reason=NULL
                WHERE device_id=?
                """, nonce(), speakers.getFirst(), b.device);
        return new Status("armed", b.petName, null, null, b.wakeProfiles ? "applied" : null);
    }

    @Transactional
    public Take claim(String mac, String revision) {
        if (!Boolean.TRUE.equals(db.queryForObject("""
                SELECT EXISTS (SELECT 1 FROM ai_s31_initialization i JOIN ai_device d
                  ON BINARY d.id=BINARY i.device_id
                WHERE BINARY d.mac_address=BINARY ? AND i.state='armed' AND i.expires_at > UTC_TIMESTAMP(3))
                """, Boolean.class, mac))) return null;
        Binding b = board(mac, revision, true);
        if (b == null) return null;
        Run row = run(b);
        if (row == null || !row.active || !row.state.equals("armed")
                || (b.wakeProfiles && !row.wakeStatus().equals("applied"))) return null;
        return change(b, row.attempt, "armed", "claimed", null) ? new Take(row.attempt, b.petName) : null;
    }

    @Transactional
    public boolean ready(String mac, String revision, String attempt, Display screen) {
        if (!validAttempt(attempt) || screen == null || screen.cardId == null
                || !screen.cardId.matches("s31-voice-[0-9a-f]{20}") || screen.cardRevision <= 0
                || screen.presentedRevision < screen.cardRevision || screen.lcdFlushCount <= 0) return false;
        Binding b = board(mac, revision, true);
        return b != null && (screen.petName == null || b.petName.equals(screen.petName))
                && change(b, attempt, "claimed", "reading", null);
    }

    public static boolean acceptsPcmLength(int length) {
        return length >= MIN_SAMPLE_BYTES && length <= SAMPLE_BYTES && length % 2 == 0;
    }

    public boolean compare(String mac, String revision, String attempt, byte[] pcm) {
        if (!validAttempt(attempt) || !acceptsPcmLength(pcm.length)) return rejectVoice("invalid_request");
        Binding b = board(mac, revision, false);
        if (b == null) return rejectVoice("binding_unavailable");
        Run row = run(b);
        if (row == null || !row.active || !row.state.equals("reading") || !attempt.equals(row.attempt)) {
            return rejectVoice("attempt_not_reading");
        }
        if (!speakerCurrent(b, row.speaker)) return rejectVoice("template_unavailable");
        if (!change(b, attempt, "reading", "comparing", null)) return rejectVoice("reading_state_changed");
        S31InitializationVoiceCheck.Match match = new S31InitializationVoiceCheck.Match(null, "voice_unavailable");
        try {
            match = voice.identify(row.speaker, pcm);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            LOG.info("S31 initialization voice comparison interrupted");
        } catch (IOException unavailable) {
            LOG.info("S31 initialization voice provider request failed");
        }
        Binding current = board(mac, revision, false);
        if (current == null || !b.equals(current)) return rejectVoice("binding_changed_during_compare");
        Double score = match.score();
        if (score == null || !speakerCurrent(current, row.speaker)) {
            String reason = score == null ? match.retryReason() : "voice_unavailable";
            if (!change(current, attempt, "comparing", "retry", null, reason)) return rejectVoice("retry_state_changed");
            if (score != null) return rejectVoice("template_changed_during_compare");
            return false;
        }
        if (!change(current, attempt, "comparing", "complete", score)) return rejectVoice("completion_state_changed");
        return true;
    }

    private static boolean rejectVoice(String reason) {
        LOG.info("S31 initialization voice comparison rejected ({})", reason);
        return false;
    }

    private boolean speakerCurrent(Binding b, String speaker) {
        return Boolean.TRUE.equals(db.queryForObject("""
                SELECT EXISTS(SELECT 1 FROM ai_agent_voice_print WHERE BINARY id=BINARY ?
                    AND BINARY agent_id=BINARY ? AND creator=? AND BINARY source_name=BINARY '主人')
                """, Boolean.class, speaker, b.agent, b.owner));
    }

    private boolean change(Binding b, String attempt, String before, String after, Double score) {
        return change(b, attempt, before, after, score, null);
    }

    private boolean change(Binding b, String attempt, String before, String after, Double score, String reason) {
        return db.update("""
                UPDATE ai_s31_initialization i
                JOIN ai_pet_profile p ON BINARY p.child_id=BINARY i.child_id
                JOIN ai_device d ON BINARY d.id=BINARY i.device_id AND BINARY d.agent_id=BINARY i.agent_id
                    AND d.user_id=i.owner_id
                JOIN ai_device_credential k ON BINARY k.device_id=BINARY d.id AND BINARY k.mac=BINARY d.mac_address
                JOIN ai_child_primary_device l ON BINARY l.child_id=BINARY i.child_id
                    AND BINARY l.agent_id=BINARY d.agent_id AND BINARY l.device_mac=BINARY d.mac_address
                SET i.state=?,i.similarity=?,i.retry_reason=?,
                    i.expires_at=CASE WHEN ? IN ('complete','retry') THEN NULL ELSE i.expires_at END
                WHERE i.device_id=? AND i.agent_id=? AND i.owner_id=? AND i.child_id=?
                  AND i.credential_revision=? AND BINARY SHA2(k.sealed_key,256)=BINARY i.credential_revision
                  AND BINARY i.pet_name=BINARY p.pet_name AND p.enabled=TRUE
                  AND i.attempt_id=? AND i.state=? AND i.expires_at > UTC_TIMESTAMP(3)
                """, after, score, reason, after, b.device, b.agent, b.owner, b.child, b.revision, attempt, before) == 1;
    }

    @Transactional
    public void cancel(String mac, String revision, String attempt, String reason) {
        if (!validAttempt(attempt)) return;
        Binding b = board(mac, revision, true);
        if (b == null) return;
        Run row = run(b);
        if (row != null && row.active && List.of("claimed", "reading", "comparing").contains(row.state)) {
            String safeReason = reason != null && CANCEL_REASONS.contains(reason) ? reason : "read_interrupted";
            change(b, attempt, row.state, "retry", null, safeReason);
        }
    }

    private static boolean validAttempt(String id) {
        return id != null && id.matches("[0-9a-f]{32}");
    }

    private static String nonce() {
        return UUID.randomUUID().toString().replace("-", "");
    }
}

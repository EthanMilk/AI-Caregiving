package xiaozhi.modules.device.service;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import xiaozhi.modules.agent.service.AgentService;
import xiaozhi.modules.agent.vo.AgentInfoVO;
import xiaozhi.modules.device.entity.DeviceEntity;
import xiaozhi.modules.pet.PetService;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Objects;

@Service
@RequiredArgsConstructor
public class DeviceVoiceConfigService {
    private static final long RECEIPT_RETENTION_MS = 7L * 86400000;
    private final AgentService agents;
    private final DeviceService devices;
    private final ChildPrimaryDeviceService primaryDevices;
    private final PetService pets;
    private final JdbcTemplate db;
    private final ObjectMapper json;

    public record RoleConfig(String roleName, Integer savedVersion, String companionName, List<DeviceConfig> devices) {}
    public record DeviceConfig(String id, String board, String alias, String presence, String status,
                               LoadedConfig loaded, PlayedVoice playback) {}
    public record LoadedConfig(int version, long loadedAt, String asr, String llm, String tts, String voice) {}
    public record PlayedVoice(String name, long confirmedAt, boolean matchesSaved, boolean currentSession) {}

    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public RoleConfig read(String agentId, Long userId) throws JsonProcessingException {
        var agent = agents.getAgentById(agentId, userId);
        var binding = primaryDevices.context(agent.getUserId(), agent.getId());
        boolean childLinked = Boolean.TRUE.equals(binding.get("childLinked"));
        String primaryMac = Objects.toString(binding.get("primaryMac"), "");
        String companionName = childLinked && !primaryMac.isEmpty()
                ? pets.configuredCompanionName((String) binding.get("childId")) : null;
        long now = System.currentTimeMillis();
        var result = new ArrayList<DeviceConfig>();
        for (var device : devices.getUserDevices(agent.getUserId(), agent.getId())) {
            if (!childLinked || primaryMac.equalsIgnoreCase(device.getMacAddress())) {
                result.add(readDevice(device, agent, now));
            }
        }
        return new RoleConfig(agent.getAgentName(), agent.getCurrentVersionNo(), companionName, result);
    }

    private DeviceConfig readDevice(DeviceEntity device, AgentInfoVO agent, long now) throws JsonProcessingException {
        String mac = DeviceDiagnosticsService.mac(device.getMacAddress());
        var states = db.queryForList(
                "SELECT * FROM ai_device_diagnostic_state WHERE mac=? AND received_at>=?",
                mac, now - RECEIPT_RETENTION_MS);
        Map<String, Object> state = states.isEmpty() ? Map.of() : states.getFirst();
        String presence = DeviceDiagnosticsService.presence(state, now);
        var receipts = db.queryForList("""
                SELECT connection_id, body_json FROM ai_device_diagnostic_event
                WHERE mac=? AND kind='VOICE_CONFIG' AND occurred_at>=?
                    AND BINARY JSON_UNQUOTE(JSON_EXTRACT(body_json,'$.bindingId'))=BINARY ?
                    AND BINARY JSON_UNQUOTE(JSON_EXTRACT(body_json,'$.agentId'))=BINARY ?
                ORDER BY occurred_at DESC, id DESC LIMIT 1
                """, mac, now - RECEIPT_RETENTION_MS, device.getId(), device.getAgentId());
        if (receipts.isEmpty()) {
            return new DeviceConfig(device.getId(), device.getBoard(), device.getAlias(), presence, "UNKNOWN", null, null);
        }
        var entry = receipts.getFirst();
        var receipt = json.readValue(entry.get("body_json").toString(), DeviceDiagnosticsService.VoiceConfig.class);
        String session = (String) entry.get("connection_id");
        boolean currentConnection = Objects.equals(session, state.get("connection_id"));
        String status = applicationStatus(agent.getCurrentVersionNo(), receipt.versionNo(), presence, currentConnection);
        var loaded = new LoadedConfig(receipt.versionNo(), receipt.loadedAt(),
                modelName(receipt.asrId(), "ASR"), modelName(receipt.llmId(), "LLM"),
                modelName(receipt.ttsId(), "TTS"), voiceName(receipt.voiceId(), receipt.ttsId(), device.getUserId()));
        var playback = readPlayback(mac, session, receipt, agent, currentConnection && "READY".equals(presence));
        return new DeviceConfig(device.getId(), device.getBoard(), device.getAlias(), presence, status, loaded, playback);
    }

    private PlayedVoice readPlayback(String mac, String session, DeviceDiagnosticsService.VoiceConfig config,
                                     AgentInfoVO agent, boolean currentSession) {
        // The provider can reload a timbre for each answer. Use the turn's actual device-write receipt.
        var turns = db.queryForList("""
                SELECT JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.voice')) AS voice, r.occurred_at AS confirmed_at
                FROM ai_device_diagnostic_event t
                JOIN ai_device_diagnostic_event r ON r.id=CONCAT(t.id,'-1')
                    AND r.mac=t.mac AND r.connection_id=t.connection_id AND r.kind='PLAYBACK'
                WHERE t.mac=? AND t.connection_id=? AND t.kind='TURN' AND t.occurred_at>=?
                    AND JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.audioSource'))='CLOUD_TTS'
                    AND JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.outcome')) IN ('SENT','INTERRUPTED')
                ORDER BY t.occurred_at DESC, t.id DESC LIMIT 1
                """, mac, session, config.loadedAt());
        if (turns.isEmpty()) return null;
        var turn = turns.getFirst();
        if (!(turn.get("voice") instanceof String code) || code.isBlank()) return null;
        var labels = db.queryForList("""
                SELECT v.id, v.name FROM ai_tts_voice v
                JOIN ai_model_config m ON m.id=v.tts_model_id
                WHERE v.tts_model_id=? AND (BINARY v.tts_voice=BINARY ? OR (
                    JSON_UNQUOTE(JSON_EXTRACT(m.config_json,'$.type'))='siliconflow'
                    AND BINARY v.tts_voice=BINARY CONCAT(JSON_UNQUOTE(JSON_EXTRACT(m.config_json,'$.model')), ':', ?)))
                ORDER BY v.id
                """, config.ttsId(), code, code);
        var selected = labels.stream().filter(row -> Objects.equals(row.get("id"), agent.getTtsVoiceId())).findFirst();
        Map<String, Object> label = selected.orElse(labels.isEmpty() ? Map.of() : labels.getFirst());
        boolean matchesSaved = Objects.equals(config.ttsId(), agent.getTtsModelId()) && selected.isPresent();
        return new PlayedVoice(Objects.toString(label.get("name"), code),
                ((Number) turn.get("confirmed_at")).longValue(), matchesSaved, currentSession);
    }

    static String applicationStatus(Integer savedVersion, int loadedVersion, String presence, boolean currentConnection) {
        if (savedVersion == null) return "UNKNOWN";
        if (savedVersion != loadedVersion) return "PENDING";
        return currentConnection && "READY".equals(presence) ? "APPLIED" : "LAST_LOADED";
    }

    private String modelName(String id, String type) {
        var names = db.queryForList("SELECT model_name FROM ai_model_config WHERE id=? AND model_type=?",
                String.class, id, type);
        return names.isEmpty() ? id : names.getFirst();
    }

    private String voiceName(String id, String modelId, Long deviceOwner) {
        if (id == null) return null;
        var names = db.queryForList("SELECT name FROM ai_tts_voice WHERE id=? AND tts_model_id=?",
                String.class, id, modelId);
        if (!names.isEmpty()) return names.getFirst();
        var clones = db.queryForList("SELECT name FROM ai_voice_clone WHERE id=? AND user_id=?",
                String.class, id, deviceOwner);
        return clones.isEmpty() ? null : clones.getFirst();
    }
}

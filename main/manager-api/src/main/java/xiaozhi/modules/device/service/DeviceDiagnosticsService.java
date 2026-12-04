package xiaozhi.modules.device.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.regex.Pattern;
import lombok.RequiredArgsConstructor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import xiaozhi.common.exception.RenException;

/** Voice connection leases and bounded diagnostic metadata. Never accepts transcript text. */
@Service
@RequiredArgsConstructor
public class DeviceDiagnosticsService {
    private final JdbcTemplate db;
    private final ObjectMapper json;
    private final DeviceService devices;
    private static final Set<String> STATES = Set.of("CONNECTING", "READY", "DISCONNECTED");
    private static final Set<String> REASONS = Set.of("CLIENT_CLOSED", "NORMAL_CLOSE", "IDLE_TIMEOUT", "HEARTBEAT_TIMEOUT", "TURN_TIMEOUT", "INIT_FAILED", "CONNECTION_LOST", "SERVER_SHUTDOWN", "INTERNAL_ERROR", "AUTH_REVOKED", "AUTH_UNAVAILABLE");
    private static final Set<String> CODES = Set.of("ASR_FAILED", "ASR_EMPTY", "LLM_FAILED", "TTS_FAILED", "NO_AUDIO", "POLICY_UNAVAILABLE", "REPLY_RECORD_FAILED", "INIT_FAILED", "HEARTBEAT_TIMEOUT", "TURN_TIMEOUT", "CONNECTION_LOST", "INTERNAL_ERROR", "DIAGNOSTICS_RECOVERED", "DEVICE_COMMAND_FAILED");
    private static final Set<String> METRICS = Set.of("captureMs", "vadQuietMs", "endpointToFirstPacketMs", "vadMs", "asrQueueMs", "asrMs", "routingQueueMs", "policyMs", "llmFirstTokenMs", "llmToTtsMs", "ttsFirstPacketMs", "firstPacketMs", "totalMs");
    private static final Set<String> OUTCOMES = Set.of("SENT", "INTERRUPTED", "ERROR", "DISCONNECTED", "NO_AUDIO");
    private static final Set<String> VOICES = Set.of(
            "alex", "anna", "bella", "benjamin", "charles", "claire", "david", "diana");
    private static final Pattern EDGE_VOICE = Pattern.compile(
            "[a-z]{2,3}(?:-[A-Za-z]{2,16}){1,3}-[A-Z][A-Za-z0-9]{0,37}Neural");
    public record Event(String id, String kind, long at, String code, String source, String outcome,
                        Map<String,Long> durations, String replyKind, String turnId, Boolean expectsPlayback,
                        String voice, String audioSource) {
        public Event(String id, String kind, long at, String code, String source, String outcome, Map<String,Long> durations, String replyKind) {
            this(id,kind,at,code,source,outcome,durations,replyKind,null,null,null,null);
        }
        public Event(String id, String kind, long at, String code, String source, String outcome, Map<String,Long> durations) {
            this(id,kind,at,code,source,outcome,durations,null);
        }
    }
    public record VoiceConfig(String bindingId, String agentId, Integer versionNo, long loadedAt,
                              String asrId, String llmId, String ttsId, String voiceId) {}
    public record Snapshot(String mac, String connectionId, long startedAt, long sequence, String state,
                           long lastSeenAt, long lastActivityAt, String reason, List<Event> events,
                           VoiceConfig voiceConfig) {
        public Snapshot(String mac, String connectionId, long startedAt, long sequence, String state,
                        long lastSeenAt, long lastActivityAt, String reason, List<Event> events) {
            this(mac, connectionId, startedAt, sequence, state, lastSeenAt, lastActivityAt, reason, events, null);
        }
    }
    public record Batch(List<Snapshot> devices) {}

    static String mac(String value) {
        if (value == null || !value.matches("(?i)[0-9a-f]{2}(:[0-9a-f]{2}){5}")) throw new RenException("设备标识无效");
        return value.toLowerCase(Locale.ROOT);
    }
    private static void identifier(String value) {
        if (value == null || !value.matches("[a-fA-F0-9-]{16,64}")) throw new RenException("诊断标识无效");
    }
    private static void timestamp(long value, long now) {
        if (value < now - 7L*86400000 || value > now + 300000) throw new RenException("诊断时间无效");
    }
    private static boolean isEdgeVoice(String voice) {
        return voice != null && voice.length() <= 64 && EDGE_VOICE.matcher(voice).matches();
    }
    static Map<String,Object> sanitize(Event e, long now) {
        if ("TURN".equals(e.kind()) && e.durations() != null) {
            var timing = new LinkedHashMap<>(e.durations());
            Map<String,Long> added = new LinkedHashMap<>();
            for (String key : List.of("challengeMs", "cloudMs", "inputReviewMs", "outputReviewMs",
                    "asrInputMs", "ownerPolicyMs", "ownerGrantMs", "screenWaitMs", "replyQueueMs",
                    "postAsrFirstMs", "pcmToQueueMs", "queueToWireMs")) {
                if (!timing.containsKey(key)) continue;
                Long value = timing.remove(key);
                if (value == null || value < 0 || value > 3600000) throw new RenException("耗时字段无效");
                added.put(key, value);
            }
            boolean arithmetic = "ARITHMETIC".equals(e.replyKind());
            var normalized = new Event(e.id(), e.kind(), e.at(), e.code(), e.source(), e.outcome(), timing,
                    arithmetic ? "UNKNOWN" : e.replyKind(), e.turnId(), e.expectsPlayback(), e.voice(), e.audioSource());
            var body = sanitizeExisting(normalized, now);
            timing.putAll(added);
            body.put("durations", timing);
            if (arithmetic) body.put("replyKind", "ARITHMETIC");
            return body;
        }
        if (!"OWNER".equals(e.kind())) return sanitizeExisting(e, now);
        identifier(e.id()); timestamp(e.at(), now); identifier(e.turnId());
        String stage = e.source();
        if (stage == null || e.outcome() == null) throw new RenException("声纹诊断结果无效");
        String suffix = switch (stage) {
            case "VOICE" -> "-2"; case "WORDS" -> "-3"; case "CAPTURE" -> "-4"; case "EXIT" -> "-5";
            case "CUE" -> "-6"; case "ASR" -> "-7"; default -> "";
        };
        boolean valid = switch (stage) {
            case "VOICE" -> Set.of("MATCH","MATCH_CODE","SPEAKER","SPEAKER_CHANGE","NO_SPEECH","NO_MATCH","PLAYBACK_OR_UNCERTAIN",
                    "PROVIDER_ERROR","PROVIDER_TIMEOUT","INVALID_SAMPLE","ACCESS_DENIED","OWNER_UNAVAILABLE",
                    "PROFILE_DISABLED","VOICEPRINT_SKIPPED").contains(e.outcome());
            case "WORDS" -> Set.of("ACCEPT","REPEAT","IGNORE","NON_SPEECH").contains(e.outcome());
            case "CAPTURE" -> "ENDPOINT".equals(e.outcome());
            case "CUE" -> "WRITTEN".equals(e.outcome());
            case "ASR" -> Set.of("OK","CLOUD_TIMEOUT","CLOUD_UNAVAILABLE","SUPERSEDED").contains(e.outcome());
            case "EXIT" -> Set.of("OUTSIDE_WINDOW","SUPERSEDED","INVALID_CAPTURE","QUEUE_FULL","QUEUE_EXPIRED",
                    "UNROUTED","PRIOR_OUTPUT","ROUTE_ERROR","CLOUD_TIMEOUT","CLOUD_UNAVAILABLE").contains(e.outcome());
            default -> false;
        };
        if (!valid || !e.id().equals(e.turnId() + suffix)) throw new RenException("声纹诊断结果无效");
        Map<String,Object> body = new LinkedHashMap<>();
        body.put("id",e.id()); body.put("at",e.at()); body.put("kind",e.kind()); body.put("turnId",e.turnId());
        body.put("source",stage); body.put("outcome",e.outcome());
        if (e.durations() != null && !e.durations().isEmpty()) {
            Set<String> allowed = Set.of("captureVersion","captureMs","thresholdMilli","scoreMilli","voicedMs","comparedMs",
                    "rms","peak","clipped","windowStartMs","windowScoreMilli","windowMarginMilli","windowMarginCutMilli",
                    "challengeMs","cloudMs","attempts","firstAttemptMs","secondAttemptMs","cueMs");
            for (var entry : e.durations().entrySet()) {
                String k = entry.getKey();
                Long v = entry.getValue();
                if (!allowed.contains(k) || v == null || v < (k.endsWith("Milli") ? -2000 : 0) || v > 3600000)
                    throw new RenException("声纹诊断数值无效");
            }
            body.put("durations", e.durations());
        }
        return body;
    }

    private static Map<String,Object> sanitizeExisting(Event e, long now) {
        identifier(e.id()); timestamp(e.at(), now);
        Map<String,Object> body = new LinkedHashMap<>();
        body.put("id", e.id()); body.put("at", e.at()); body.put("kind", e.kind());
        if ("FAULT".equals(e.kind())) {
            if (!"TTS_VOICE_SELECTION_FAILED".equals(e.code()) && !CODES.contains(e.code())) throw new RenException("诊断错误码无效");
            body.put("code", e.code());
        } else if ("PLAYBACK".equals(e.kind())) {
            identifier(e.turnId());
            if (!e.id().equals(e.turnId()+"-1")) throw new RenException("播放回执轮次无效");
            Map<String,Long> timing = e.durations() == null ? Map.of() : e.durations();
            Long deviceWrite = timing.get("deviceWriteMs");
            if (!timing.isEmpty() && (timing.size() != 1 || deviceWrite == null || deviceWrite < 0 || deviceWrite > 120000))
                throw new RenException("设备播放计时无效");
            body.put("turnId",e.turnId());
            body.put("durations",timing);
        } else if ("TURN".equals(e.kind())) {
            if (!Set.of("AUDIO", "TEXT").contains(e.source()) || !OUTCOMES.contains(e.outcome())) throw new RenException("诊断阶段无效");
            Map<String,Long> metrics = new LinkedHashMap<>();
            if (e.durations() != null) {
                for (var entry : e.durations().entrySet()) {
                    Long value = entry.getValue();
                    if (!METRICS.contains(entry.getKey()) || value == null || value < 0 || value > 3600000)
                        throw new RenException("耗时字段无效");
                    metrics.put(entry.getKey(),value);
                }
            }
            String replyKind = e.replyKind() == null ? "UNKNOWN" : e.replyKind();
            if (!Set.of("MODEL","FIXED","FALLBACK","UNKNOWN","CONTROL","EDUCATION").contains(replyKind)) throw new RenException("回复类型无效");
            body.put("source",e.source()); body.put("outcome",e.outcome()); body.put("durations",metrics); body.put("replyKind",replyKind);
            if ("CLOUD_TTS".equals(e.audioSource()) && "zh_female_vv_uranus_bigtts".equals(e.voice()))
                body.put("voice", "Vivi 2.0");
            else if (e.voice() != null && (VOICES.contains(e.voice())
                    || ("CLOUD_TTS".equals(e.audioSource()) && isEdgeVoice(e.voice()))))
                body.put("voice", e.voice());
            if (e.audioSource()!=null && Set.of("CLOUD_TTS","RECORDING","MIXED").contains(e.audioSource()))
                body.put("audioSource",e.audioSource());
            if (Boolean.TRUE.equals(e.expectsPlayback())) body.put("expectsPlayback",true);
        } else throw new RenException("诊断类型无效");
        return body;
    }
    @Transactional
    public void ingest(Batch batch) throws Exception {
        if (batch == null || batch.devices() == null || batch.devices().size()>25) throw new RenException("诊断批次无效");
        long now = System.currentTimeMillis();
        for (Snapshot s : batch.devices()) {
            String device = mac(s.mac()); identifier(s.connectionId()); timestamp(s.lastSeenAt(),now); timestamp(s.lastActivityAt(),now);
            if (s.startedAt()<=0 || s.startedAt()>now+300000 || s.lastSeenAt()<s.startedAt() || s.lastActivityAt()<s.startedAt()) throw new RenException("连接时间无效");
            if (!STATES.contains(s.state()) || s.sequence()<1 || (s.reason()!=null && !REASONS.contains(s.reason())) || s.events()==null || s.events().size()>100) throw new RenException("诊断状态无效");
            // Only known devices are retained. Child transcript permissions do not apply to metadata.
            if (db.queryForObject("SELECT COUNT(*) FROM ai_device WHERE mac_address=?", Long.class,device)==0) continue;
            db.update("INSERT IGNORE INTO ai_device_diagnostic_state(mac,connection_id,started_at,sequence_no,state,last_seen_at,last_activity_at,reason,received_at) VALUES(?,?,?,?,?,?,?,?,?)",device,s.connectionId(),s.startedAt(),0,s.state(),s.lastSeenAt(),s.lastActivityAt(),s.reason(),now);
            var old = db.queryForMap("SELECT * FROM ai_device_diagnostic_state WHERE mac=? FOR UPDATE",device);
            if (shouldReplace(old,s)) {
                db.update("UPDATE ai_device_diagnostic_state SET connection_id=?,started_at=?,sequence_no=?,state=?,last_seen_at=?,last_activity_at=?,reason=?,received_at=? WHERE mac=?",s.connectionId(),s.startedAt(),s.sequence(),s.state(),s.lastSeenAt(),s.lastActivityAt(),s.reason(),now,device);
                ingestVoiceConfig(device, s, now);
            }
            for (Event e : s.events()) {
                var body = sanitize(e,now);
                if (body.get("voice") instanceof String voice && isEdgeVoice(voice)
                        && !Boolean.TRUE.equals(db.queryForObject("""
                            SELECT EXISTS (SELECT 1 FROM ai_tts_voice v
                                JOIN ai_model_config m ON m.id=v.tts_model_id
                                WHERE BINARY v.tts_voice=BINARY ? AND m.model_type='TTS'
                                  AND JSON_UNQUOTE(JSON_EXTRACT(m.config_json,'$.type'))='edge')
                            """, Boolean.class, voice))) {
                    body.remove("voice");
                }
                db.update("INSERT IGNORE INTO ai_device_diagnostic_event(id,mac,connection_id,kind,occurred_at,body_json) VALUES(?,?,?,?,?,?)",e.id(),device,s.connectionId(),e.kind(),e.at(),json.writeValueAsString(body));
            }
        }
    }

    private void ingestVoiceConfig(String mac, Snapshot snapshot, long now) throws Exception {
        VoiceConfig config = snapshot.voiceConfig();
        if (!validVoiceConfig(snapshot, now)) return;
        if (db.queryForObject(
                "SELECT COUNT(*) FROM ai_device WHERE id=? AND BINARY agent_id=BINARY ? AND mac_address=?",
                Long.class, config.bindingId(), config.agentId(), mac) == 0) return;
        String key = "voice-config:" + mac + ":" + snapshot.connectionId();
        String id = UUID.nameUUIDFromBytes(key.getBytes(StandardCharsets.UTF_8)).toString();
        db.update("INSERT IGNORE INTO ai_device_diagnostic_event(id,mac,connection_id,kind,occurred_at,body_json) VALUES(?,?,?,?,?,?)",
                id, mac, snapshot.connectionId(), "VOICE_CONFIG", config.loadedAt(), json.writeValueAsString(config));
    }

    static boolean validVoiceConfig(Snapshot snapshot, long now) {
        VoiceConfig config = snapshot.voiceConfig();
        return config != null && !"CONNECTING".equals(snapshot.state())
                && config.versionNo() != null && config.versionNo() >= 0
                && config.loadedAt() >= Math.max(snapshot.startedAt(), now - 7L * 86400000)
                && config.loadedAt() <= now + 300000
                // Older registrations used the device MAC as the row identifier.
                && (configIdentifier(config.bindingId()) || (config.bindingId() != null
                    && config.bindingId().equalsIgnoreCase(snapshot.mac())))
                && configIdentifier(config.agentId())
                && configIdentifier(config.asrId()) && configIdentifier(config.llmId())
                && configIdentifier(config.ttsId())
                && (config.voiceId() == null || configIdentifier(config.voiceId()));
    }

    private static boolean configIdentifier(String value) {
        return value != null && value.matches("[A-Za-z0-9_\\-]{1,64}");
    }
    static boolean shouldReplace(Map<String,Object> old, Snapshot s) {
        long started=((Number)old.get("started_at")).longValue();
        if (s.connectionId().equals(old.get("connection_id"))) {
            if ("DISCONNECTED".equals(old.get("state")) && !"DISCONNECTED".equals(s.state())) return false;
            return s.sequence()>((Number)old.get("sequence_no")).longValue();
        }
        return s.startedAt()>started;
    }
    static String presence(Map<String,Object> state, long now) {
        if (state.isEmpty()) return "UNKNOWN";
        if ("DISCONNECTED".equals(state.get("state"))) return "DISCONNECTED";
        long seen=((Number)state.get("last_seen_at")).longValue(), received=((Number)state.get("received_at")).longValue();
        if (now-Math.min(seen,received)>45000) return "STALE";
        return state.get("state").toString();
    }
    public Map<String,Object> read(String address) throws Exception {
        String device = mac(address);
        if (devices.getOwnedDeviceByMacAddress(device)==null) throw new RenException("设备不存在或无权访问");
        return readAuthorized(device);
    }
    public Map<String,Object> readHardware(String address) {
        var device=devices.getOwnedDeviceByMacAddress(mac(address));
        if(device==null)throw new RenException("设备不存在或无权访问");
        Object raw=devices.callDeviceTool(device.getId(),"self.get_device_status",Map.of());
        if(!(raw instanceof Map<?,?> status))return Map.of("available",false);
        Map<String,Object> result=new LinkedHashMap<>();
        result.put("available",true);
        if(status.get("battery") instanceof Map<?,?> battery && battery.get("level") instanceof Number level
            && level.doubleValue()>=0 && level.doubleValue()<=100){
            result.put("batteryPercent",level.intValue());
            if(battery.get("charging") instanceof Boolean charging)result.put("charging",charging);
        }
        if(status.get("network") instanceof Map<?,?> network){
            if(network.get("type") instanceof String type && Set.of("wifi","ethernet","cellular").contains(type))
                result.put("networkType",type);
            if(network.get("signal") instanceof String signal && Set.of("strong","medium","weak").contains(signal))
                result.put("networkSignal",signal);
        }
        return result;
    }
    /** Caller must first authorize the device owner or its bound child's family membership. */
    public Map<String,Object> readAuthorized(String address) throws Exception {
        String device = mac(address);
        var rows=db.queryForList("SELECT * FROM ai_device_diagnostic_state WHERE mac=? AND received_at>=?",device,System.currentTimeMillis()-7L*86400000);
        Map<String,Object> state=rows.isEmpty()?Map.of():rows.get(0);
        List<Map<String,Object>> faults=history(device,"FAULT",20), turns=history(device,"TURN",100);
        List<Long> waits=ordinaryWaits(history(device,"TURN",100,true));
        Map<String,Object> result=new LinkedHashMap<>();
        result.put("mac",device); result.put("presence",presence(state,System.currentTimeMillis())); result.put("serverTime",System.currentTimeMillis()); result.put("state",state);
        result.put("faults",faults); result.put("turns",turns.subList(0,Math.min(20,turns.size())));
        Map<String,Object> stats=new LinkedHashMap<>(); stats.put("sampleCount",waits.size());
        stats.put("p50Ms",percentile(waits,.5)); stats.put("p95Ms",percentile(waits,.95));
        stats.put("window","普通语音问答：最近7天最多100轮已下发的模型回复，不含固定说明、兜底及中断"); result.put("stats",stats);
        var measuredTurns = history(device, "TURN", 100, " AND JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.replyKind'))='MODEL' AND JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.source'))='AUDIO'");
        stats.put("deviceTiming",deviceTiming(measuredTurns));
        result.put("playbackConfirmed",false); // The codec write does not establish acoustic playback.
        return result;
    }
    static Map<String,Long> deviceTiming(List<Map<String,Object>> turns) {
        long within=0, withinTwo=0, overThree=0, silent=0, noStart=0;
        long interruptedBefore=0, interruptedAfter=0, interruptedSent=0, errors=0;
        List<Long> measured = new ArrayList<>();
        for (var turn : turns) {
            if ("NO_AUDIO".equals(turn.get("outcome"))) silent++;
            boolean wrote = Boolean.TRUE.equals(turn.get("outputWritten")) || turn.get("deviceWriteMs") instanceof Number;
            boolean sent = turn.get("durations") instanceof Map<?,?> d && d.get("firstPacketMs") instanceof Number;
            if (!sent && !wrote) noStart++;
            if ("ERROR".equals(turn.get("outcome"))) errors++;
            if ("INTERRUPTED".equals(turn.get("outcome"))) {
                if (wrote) interruptedAfter++;
                else if (sent) interruptedSent++;
                else interruptedBefore++;
            }
            if (turn.get("deviceWriteMs") instanceof Number n) {
                long ms=n.longValue();
                measured.add(ms);
                if (ms <= 1000) within++;
                if (ms <= 2000) withinTwo++;
                if (ms > 3000) overThree++;
            }
        }
        measured.sort(Long::compare);
        Map<String,Long> result=new LinkedHashMap<>();
        long count=measured.size();
        result.put("total",(long)turns.size()); result.put("within",within); result.put("over",count-within);
        result.put("noAudio",silent); result.put("unmeasured",turns.size()-count); result.put("measured",count);
        result.put("withinTwo",withinTwo); result.put("overThree",overThree); result.put("noStart",noStart);
        result.put("interruptedBefore",interruptedBefore); result.put("interruptedAfter",interruptedAfter);
        result.put("interruptedSent",interruptedSent); result.put("errors",errors);
        if (!measured.isEmpty()) {
            result.put("maxMs",measured.get(measured.size()-1));
            result.put("p50Ms",percentile(measured,.50)); result.put("p95Ms",percentile(measured,.95));
        }
        return result;
    }
    static Long percentile(List<Long> sorted,double p) { return sorted.isEmpty()?null:sorted.get(Math.max(0,(int)Math.ceil(sorted.size()*p)-1)); }
    static List<Long> ordinaryWaits(List<Map<String,Object>> turns) {
        return turns.stream().filter(t->"MODEL".equals(t.get("replyKind")) && "AUDIO".equals(t.get("source")) && "SENT".equals(t.get("outcome")))
            .map(t->(Map<?,?>)t.get("durations")).filter(Objects::nonNull).filter(m->m.get("firstPacketMs") instanceof Number)
            .map(m->((Number)m.get("firstPacketMs")).longValue()).sorted().toList();
    }
    private List<Map<String,Object>> history(String mac,String kind,int limit) throws Exception {
        return history(mac,kind,limit,false);
    }
    private List<Map<String,Object>> history(String mac,String kind,int limit,boolean ordinary) throws Exception {
        String filter = ordinary ? " AND JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.replyKind'))='MODEL' AND JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.source'))='AUDIO' AND JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.outcome'))='SENT'" : "";
        return history(mac, kind, limit, filter);
    }
    private List<Map<String,Object>> history(String mac,String kind,int limit,String filter) throws Exception {
        List<Map<String,Object>> result=new ArrayList<>();
        String voiceConfig = ("TURN".equals(kind)) ? """
                ,CASE WHEN JSON_EXTRACT(t.body_json,'$.voice') IS NULL
                      AND JSON_UNQUOTE(JSON_EXTRACT(t.body_json,'$.audioSource'))='CLOUD_TTS' THEN (
                    SELECT v.body_json FROM ai_device_diagnostic_event v
                    WHERE v.mac=t.mac AND v.connection_id=t.connection_id AND v.kind='VOICE_CONFIG'
                        AND v.occurred_at<=t.occurred_at
                    ORDER BY v.occurred_at DESC,v.id DESC LIMIT 1) END AS voice_config
                """ : "";
        String sql = "SELECT t.body_json,r.body_json AS receipt" + voiceConfig + " FROM ai_device_diagnostic_event t "
                +"LEFT JOIN ai_device_diagnostic_event r ON r.id=CONCAT(t.id,'-1') AND r.kind='PLAYBACK' "
                +"AND r.mac=t.mac AND r.connection_id=t.connection_id "
                +"WHERE t.mac=? AND t.kind=? AND t.occurred_at>=?"+filter+" ORDER BY t.occurred_at DESC,t.id DESC LIMIT ?";
        for(var row:db.queryForList(sql,mac,kind,System.currentTimeMillis()-7L*86400000,limit)) {
            Map<String,Object> turn=json.readValue(row.get("body_json").toString(),new TypeReference<>(){});
            if (row.get("voice_config") != null) {
                var configured = json.readTree(row.get("voice_config").toString());
                if ("TTS_DoubaoTTS".equals(configured.path("ttsId").asText())
                        && "TTS_DoubaoTTS_Vivi2".equals(configured.path("voiceId").asText())) {
                    turn.put("voice","Vivi 2.0（会话音色）");
                }
            }
            if (row.get("receipt") != null) {
                var receipt=json.readTree(row.get("receipt").toString());
                turn.put("outputWritten",true);
                var ms=receipt.path("durations").path("deviceWriteMs");
                if (ms.isIntegralNumber()) turn.put("deviceWriteMs",ms.longValue());
            }
            result.add(turn);
        }
        return result;
    }
    @Scheduled(fixedDelay=3600000) public void retention() {
        long cutoff=System.currentTimeMillis()-7L*86400000;
        db.update("DELETE FROM ai_device_diagnostic_event WHERE occurred_at<?",cutoff);
        db.update("DELETE FROM ai_device_diagnostic_state WHERE received_at<?",cutoff);
    }
}

package xiaozhi.modules.device.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

class DeviceDiagnosticsServiceTest {
    @Test void voiceConfigRequiresAnInitializedConnectionAndOnlyAcceptsIdentifiers() {
        long now = System.currentTimeMillis();
        var loaded = new DeviceDiagnosticsService.VoiceConfig("device", "role", 8, now,
                "ASR_FunASR", "LLM_SF_GLM4", "TTS_Siliconflow", "voice-row");
        var ready = new DeviceDiagnosticsService.Snapshot("30:ed:a0:2b:76:d0", "a".repeat(32),
                now - 10, 1, "READY", now, now, null, List.of(), loaded);
        assertTrue(DeviceDiagnosticsService.validVoiceConfig(ready, now));
        var connecting = new DeviceDiagnosticsService.Snapshot(ready.mac(), ready.connectionId(),
                ready.startedAt(), 1, "CONNECTING", now, now, null, List.of(), loaded);
        assertFalse(DeviceDiagnosticsService.validVoiceConfig(connecting, now));
        var malformed = new DeviceDiagnosticsService.VoiceConfig("device", "role", 8, now,
                "ASR_FunASR", "https://example.invalid", "TTS_Siliconflow", null);
        var invalid = new DeviceDiagnosticsService.Snapshot(ready.mac(), ready.connectionId(),
                ready.startedAt(), 1, "READY", now, now, null, List.of(), malformed);
        assertFalse(DeviceDiagnosticsService.validVoiceConfig(invalid, now));
    }

    @Test void aLegacyMacRowIdOnlyMatchesItsOwnDevice() {
        long now = System.currentTimeMillis();
        String mac = "02:27:00:00:00:01";
        var legacy = new DeviceDiagnosticsService.VoiceConfig(mac, "role", 8, now,
                "ASR_FunASR", "LLM_SF_GLM4", "TTS_Siliconflow", "voice-row");
        var ready = new DeviceDiagnosticsService.Snapshot(mac, "a".repeat(32), now - 10, 1,
                "READY", now, now, null, List.of(), legacy);
        assertTrue(DeviceDiagnosticsService.validVoiceConfig(ready, now));
        var otherMac = new DeviceDiagnosticsService.Snapshot("02:27:00:00:00:02", ready.connectionId(),
                ready.startedAt(), ready.sequence(), "READY", now, now, null, List.of(), legacy);
        assertFalse(DeviceDiagnosticsService.validVoiceConfig(otherMac, now));
    }

    @Test void codecReceiptIsAssociatedWithOneTurnAndMissingMeasurementsStayVisible() {
        long now = System.currentTimeMillis();
        String parent = "a".repeat(32);
        var receipt = new DeviceDiagnosticsService.Event(parent+"-1","PLAYBACK",now,null,null,null,
                Map.of("deviceWriteMs",780L),null,parent,null,null,null);
        assertEquals(parent, DeviceDiagnosticsService.sanitize(receipt,now).get("turnId"));
        var wrong = new DeviceDiagnosticsService.Event(parent+"-1","PLAYBACK",now,null,null,null,
                Map.of(),null,"b".repeat(32),null,null,null);
        assertThrows(RuntimeException.class,()->DeviceDiagnosticsService.sanitize(wrong,now));
        var timeout = new DeviceDiagnosticsService.Event("c".repeat(32),"TURN",now,null,"AUDIO",
                "OUTPUT_REVIEW_TIMEOUT",Map.of("outputReviewMs",1200L),"MODEL",null,null,null,null);
        assertEquals("OUTPUT_REVIEW_TIMEOUT",DeviceDiagnosticsService.sanitize(timeout,now).get("outcome"));
        var stats = DeviceDiagnosticsService.deviceTiming(List.of(Map.of("deviceWriteMs",780),
                Map.of("deviceWriteMs",1600),Map.of("outcome","NO_AUDIO"),Map.of("outcome","SENT"),
                DeviceDiagnosticsService.sanitize(timeout,now)));
        assertAll(() -> assertEquals(5L, stats.get("total")),
                () -> assertEquals(1L, stats.get("within")),
                () -> assertEquals(1L, stats.get("over")),
                () -> assertEquals(2L, stats.get("noAudio")),
                () -> assertEquals(3L, stats.get("unmeasured")),
                () -> assertEquals(1L, stats.get("errors")),
                () -> assertEquals(1600L, stats.get("maxMs")));
    }

    @Test void acceptsEdgeVoiceCodesWithoutAllowingArbitraryVoiceMetadata() {
        long now = System.currentTimeMillis();
        for (String voice : List.of("zh-TW-HsiaoChenNeural", "zh-TW-HsiaoYuNeural", "zh-TW-YunJheNeural",
                "zh-CN-XiaoyiNeural", "zh-CN-liaoning-XiaobeiNeural", "zh-HK-HiuMaanNeural", "claire")) {
            var event = new DeviceDiagnosticsService.Event("a".repeat(32), "TURN", now, null, "AUDIO", "SENT",
                    Map.of(), "MODEL", null, true, voice, "CLOUD_TTS");
            assertEquals(voice, DeviceDiagnosticsService.sanitize(event, now).get("voice"));
        }
        var unknown = new DeviceDiagnosticsService.Event("b".repeat(32), "TURN", now, null, "AUDIO", "SENT",
                Map.of(), "MODEL", null, true, "arbitrary metadata", "CLOUD_TTS");
        assertFalse(DeviceDiagnosticsService.sanitize(unknown, now).containsKey("voice"));
    }

    @Test void edgeReceiptVoiceMustBeRegisteredInTheManagerCatalog() throws Exception {
        long now = System.currentTimeMillis();
        String mac = "30:ed:a0:2b:76:d0";
        String connection = "a".repeat(32);
        var db = mock(JdbcTemplate.class);
        when(db.queryForObject(startsWith("SELECT COUNT(*) FROM ai_device"), eq(Long.class), eq(mac)))
                .thenReturn(1L);
        when(db.queryForMap(startsWith("SELECT * FROM ai_device_diagnostic_state"), eq(mac)))
                .thenReturn(Map.of("connection_id", connection, "started_at", now, "sequence_no", 1L));
        when(db.queryForObject(startsWith("SELECT EXISTS"), eq(Boolean.class), eq("zh-CN-XiaoyiNeural")))
                .thenReturn(true);
        when(db.queryForObject(startsWith("SELECT EXISTS"), eq(Boolean.class), eq("zh-CN-UnregisteredNeural")))
                .thenReturn(false);
        var registered = new DeviceDiagnosticsService.Event("b".repeat(32), "TURN", now, null, "AUDIO", "SENT",
                Map.of(), "MODEL", null, true, "zh-CN-XiaoyiNeural", "CLOUD_TTS");
        var unknown = new DeviceDiagnosticsService.Event("c".repeat(32), "TURN", now, null, "AUDIO", "SENT",
                Map.of(), "MODEL", null, true, "zh-CN-UnregisteredNeural", "CLOUD_TTS");
        var snapshot = new DeviceDiagnosticsService.Snapshot(mac, connection, now, 1, "READY", now, now,
                null, List.of(registered, unknown));
        new DeviceDiagnosticsService(db, new ObjectMapper(), mock(DeviceService.class))
                .ingest(new DeviceDiagnosticsService.Batch(List.of(snapshot)));
        verify(db).update(startsWith("INSERT IGNORE INTO ai_device_diagnostic_event"), eq(registered.id()), eq(mac),
                eq(connection), eq("TURN"), eq(now), contains("\"voice\":\"zh-CN-XiaoyiNeural\""));
        verify(db).update(startsWith("INSERT IGNORE INTO ai_device_diagnostic_event"), eq(unknown.id()), eq(mac),
                eq(connection), eq("TURN"), eq(now), argThat(body -> !body.toString().contains("\"voice\"")));
    }

    private DeviceDiagnosticsService.Snapshot snapshot(String id,long started,long seq) {
        return new DeviceDiagnosticsService.Snapshot("30:ed:a0:2b:76:d0",id,started,seq,"READY",started,started,null,List.of());
    }
    @Test void oldDisconnectOrOlderSequenceCannotOverwriteReconnectedDevice() {
        var current=Map.<String,Object>of("connection_id","new","started_at",200L,"sequence_no",5L);
        assertFalse(DeviceDiagnosticsService.shouldReplace(current,snapshot("old",100,500)));
        assertFalse(DeviceDiagnosticsService.shouldReplace(current,snapshot("new",200,4)));
        assertTrue(DeviceDiagnosticsService.shouldReplace(current,snapshot("new",200,6)));
        assertTrue(DeviceDiagnosticsService.shouldReplace(current,snapshot("next",300,1)));
        var closed=Map.<String,Object>of("connection_id","new","started_at",200L,"sequence_no",5L,"state","DISCONNECTED");
        assertFalse(DeviceDiagnosticsService.shouldReplace(closed,snapshot("new",200,6)));
    }
    @Test void expiredServerLeaseOrOldDevicePongCannotLookOnline() {
        var state=new HashMap<String,Object>(Map.of("state","READY","last_seen_at",1000L,"received_at",1000L));
        assertEquals("READY",DeviceDiagnosticsService.presence(state,45000));
        assertEquals("STALE",DeviceDiagnosticsService.presence(state,47000));
        state.put("received_at",100000L);
        assertEquals("STALE",DeviceDiagnosticsService.presence(state,100000));
        state.put("state","DISCONNECTED");assertEquals("DISCONNECTED",DeviceDiagnosticsService.presence(state,100000));
        assertEquals("UNKNOWN",DeviceDiagnosticsService.presence(Map.of(),100000));
    }
    @Test void percentileHasExplicitEmptyAndSmallSampleBehavior() {
        assertNull(DeviceDiagnosticsService.percentile(List.of(),.95));
        assertEquals(200L,DeviceDiagnosticsService.percentile(List.of(100L,200L,900L),.5));
        assertEquals(900L,DeviceDiagnosticsService.percentile(List.of(100L,200L,900L),.95));
    }
    @Test void rawErrorsAndUnknownMetricFieldsAreRejected() {
        long now=System.currentTimeMillis();
        assertThrows(RuntimeException.class,()->DeviceDiagnosticsService.sanitize(new DeviceDiagnosticsService.Event("a".repeat(32),"FAULT",now,"raw credential",null,null,null),now));
        assertThrows(RuntimeException.class,()->DeviceDiagnosticsService.sanitize(new DeviceDiagnosticsService.Event("a".repeat(32),"TURN",now,null,"AUDIO","SENT",Map.of("content",1L)),now));
        var body=DeviceDiagnosticsService.sanitize(new DeviceDiagnosticsService.Event("a".repeat(32),"TURN",now,null,"AUDIO","SENT",Map.of("asrMs",120L)),now);
        assertEquals(Set.of("id","at","kind","source","outcome","durations","replyKind"),body.keySet());
    }
    @Test void anotherAccountCannotReadDeviceMetadata() {
        var db=mock(JdbcTemplate.class);var devices=mock(DeviceService.class);
        var service=new DeviceDiagnosticsService(db,new ObjectMapper(),devices);
        assertThrows(RuntimeException.class,()->service.read("30:ed:a0:2b:76:d0"));
        verifyNoInteractions(db);
    }
    @Test void hardwareReadoutIsOwnerOnlyAndOmitsUnreportedBatteryAndSsid() {
        String mac="30:ed:a0:2b:76:d0";
        var devices=mock(DeviceService.class);
        var service=new DeviceDiagnosticsService(mock(JdbcTemplate.class),new ObjectMapper(),devices);
        assertThrows(RuntimeException.class,()->service.readHardware(mac));
        verify(devices,never()).callDeviceTool(anyString(),anyString(),anyMap());
        var device=new xiaozhi.modules.device.entity.DeviceEntity();
        device.setId("owned");
        when(devices.getOwnedDeviceByMacAddress(mac)).thenReturn(device);
        when(devices.callDeviceTool("owned","self.get_device_status",Map.of()))
            .thenReturn(Map.of("network",Map.of("type","wifi","signal","strong","ssid","private")));
        assertEquals(Map.of("available",true,"networkType","wifi","networkSignal","strong"),service.readHardware(mac));
    }
    @Test void metricDurationsMustBeNonNegativeAndBounded() {
        long now=System.currentTimeMillis();
        for(long n:List.of(-1L,3600001L))assertThrows(RuntimeException.class,()->DeviceDiagnosticsService.sanitize(new DeviceDiagnosticsService.Event("a".repeat(32),"TURN",now,null,"AUDIO","ERROR",Map.of("totalMs",n)),now));
    }
    @Test void acousticAndBusinessQueueWaitsAreAcceptedAsSeparateContentFreeMetrics() {
        long now=System.currentTimeMillis();
        var durations=Map.of("asrQueueMs",120L,"asrMs",350L,"routingQueueMs",80L);
        var body=DeviceDiagnosticsService.sanitize(new DeviceDiagnosticsService.Event("b".repeat(32),"TURN",now,null,"AUDIO","SENT",durations),now);
        assertEquals(durations,body.get("durations"));
        assertThrows(RuntimeException.class,()->DeviceDiagnosticsService.sanitize(new DeviceDiagnosticsService.Event("b".repeat(32),"TURN",now,null,"AUDIO","SENT",Map.of("routingQueueMs",-1L)),now));
    }
    @Test void ordinaryStatisticsExcludeFixedFallbackLegacyTextAndInterruptedReplies() {
        var turns=new ArrayList<Map<String,Object>>();
        for(String kind:List.of("MODEL","FIXED","FALLBACK","UNKNOWN"))
            turns.add(Map.of("replyKind",kind,"source","AUDIO","outcome","SENT","durations",Map.of("firstPacketMs",500L)));
        turns.add(Map.of("source","AUDIO","outcome","SENT","durations",Map.of("firstPacketMs",100L,"llmFirstTokenMs",50L)));
        turns.add(Map.of("replyKind","MODEL","source","TEXT","outcome","SENT","durations",Map.of("firstPacketMs",200L)));
        turns.add(Map.of("replyKind","MODEL","source","AUDIO","outcome","INTERRUPTED","durations",Map.of("firstPacketMs",300L)));
        assertEquals(List.of(500L),DeviceDiagnosticsService.ordinaryWaits(turns));
    }
}

package xiaozhi.modules.pet;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.time.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import xiaozhi.modules.education.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

/** Independent grants are exercised through the real runtime gate. */
class PetCapabilitiesTest {
    static class Fixture implements AutoCloseable {
        Map<String,Object> child=new HashMap<>(Map.of("id","c".repeat(32),"state","PAUSED","policy_version",2,
            "cloud_consent",0,"birth_date",LocalDate.now(ZoneId.of("Asia/Shanghai")).minusYears(11)));
        Map<String,Object> education=new HashMap<>(Map.of("revision",1,"enabled",1,"cloud_consent",1));
        int revision=1,used=0;boolean petEnabled=true;String quietStart="00:00",quietEnd="00:00";
        boolean pendingFeed=false,memoryEnabled=false;
        PetService service=new PetService(mock(JdbcTemplate.class),new ObjectMapper(),mock(EducationCatalog.class),mock(EducationAi.class),mock(PlatformTransactionManager.class)) {
            @Override Map<String,Object> one(String sql,Object... args) {
                if(sql.startsWith("SELECT c.* FROM ai_monitor_child")||sql.startsWith("SELECT * FROM ai_monitor_child"))return new HashMap<>(child);
                if(sql.startsWith("SELECT revision,enabled,cloud_consent FROM ai_edu_profile"))return education;
                if(sql.startsWith("SELECT grade,enabled,cloud_consent FROM ai_edu_profile")&&education!=null){var row=new HashMap<>(education);row.put("grade",3);return row;}
                if(sql.startsWith("SELECT * FROM ai_pet_usage"))return Map.of("used_seconds",used,"last_seen",PetService.now());
                if(sql.startsWith("SELECT * FROM ai_pet_feed")&&pendingFeed)return Map.of("id","f".repeat(32),"status","RESERVED");
                return null;
            }
            @Override Map<String,Object> profile(String id) {
                var p=super.profile(id);p.put("revision",revision);p.put("enabled",petEnabled);
                p.put("memory_enabled",memoryEnabled);
                p.put("quiet_start",quietStart);p.put("quiet_end",quietEnd);return p;
            }
        };
        Map<String,Object> gate(String text,boolean heartbeat){return service.gate(Map.of("mac","02:00:00:00:00:81","text",text),heartbeat);}
        @Override public void close(){service.stop();}
    }
    @Test void withdrawingObservationPreservesSeparatelyConfirmedCompanionAndLearning() {
        try(var f=new Fixture()) {
            var r=f.gate("你好",false);assertEquals(true,r.get("allowed"));assertEquals(true,r.get("standalone"));
            assertEquals(false,r.get("monitoring"));assertEquals(true,r.get("educationAllowed"));
        }
    }
    @Test void disablingCompanionDoesNotDisableConsentedLearning() {
        try(var f=new Fixture()) {
            f.petEnabled=false;var r=f.gate("开始学习",false);
            assertEquals(true,r.get("allowed"));assertEquals(true,r.get("educationOnly"));assertEquals(false,r.get("standalone"));
        }
    }
    @Test void offlineLearningGrantDoesNotRequireSavingCompanionSettings() {
        try(var f=new Fixture()) {
            f.revision=0;
            var r=(Map<?,?>)f.service.standby(Map.of("mac","02:00:00:00:00:81","offlineCapable",true));
            assertEquals(3,r.get("offlineGrade"));assertFalse(r.containsKey("reminder"));
            assertTrue(((Number)r.get("offlineUntil")).longValue()<=Instant.now().plusSeconds(1801).getEpochSecond());
            assertEquals(0,((Map<?,?>)f.service.standby(Map.of("mac","02:00:00:00:00:81"))).get("offlineGrade"));
        }
    }
    @Test void learningAgesEighteenThroughTwentyNeverEnterChildCompanionPersona() {
        for(int age:List.of(18,19,20))try(var f=new Fixture()) {
            f.child.put("birth_date",LocalDate.now(ZoneId.of("Asia/Shanghai")).minusYears(age));
            for(boolean heartbeat:List.of(false,true)) {
                var r=f.gate("开始学习",heartbeat);assertEquals(true,r.get("allowed"));
                assertEquals(true,r.get("educationOnly"));assertEquals(false,r.get("standalone"));
                assertEquals("",r.get("prompt"));
            }
        }
    }
    @Test void independentLearningDoesNotLoadCompanionPersonalityOrFacts() {
        try(var f=new Fixture()) {
            f.petEnabled=false;f.memoryEnabled=true;
            var growth=mock(PetGrowth.class);
            org.springframework.test.util.ReflectionTestUtils.setField(f.service,"growth",growth);
            var r=f.gate("骑自行车需要注意什么",false);
            assertEquals(true,r.get("educationOnly"));assertEquals("",r.get("prompt"));
            verifyNoInteractions(growth);
        }
    }
    @Test void noSavedGrantAndDeletedProfilesNeverFallBackToOrdinaryChat() {
        try(var f=new Fixture()) {
            f.revision=0;f.education=null;assertEquals(false,f.gate("你好",false).get("allowed"));
            f.revision=1;f.child.put("state","DELETED");assertEquals(false,f.gate("你好",false).get("allowed"));
        }
    }
    @Test void displayedDefaultsEnforceTheDailyLimitBeforeFirstSave() {
        try(var f=new Fixture()) {
            f.revision=0;f.child.put("state","ACTIVE");f.child.put("cloud_consent",1);f.used=3600;
            assertEquals(false,f.gate("你好",false).get("allowed"));
        }
    }
    @Test void restHoursApplyToIndependentLearningAsWell() {
        try(var f=new Fixture()) {
            f.petEnabled=false;f.quietStart=LocalTime.now(ZoneId.of("Asia/Shanghai")).minusMinutes(1).toString().substring(0,5);
            f.quietEnd=LocalTime.now(ZoneId.of("Asia/Shanghai")).plusMinutes(2).toString().substring(0,5);
            assertEquals(false,f.gate("开始学习",false).get("allowed"));
        }
    }
    @Test void unknownProfileStateIsDeniedEvenWithOtherGrants() {
        try(var f=new Fixture()){f.child.put("state","UNKNOWN");assertEquals(false,f.gate("你好",false).get("allowed"));}
    }
    @Test void stoppingCameraOutranksQuotaRevocationAndDeletion() {
        for(String state:List.of("ACTIVE","PAUSED","DELETED"))try(var f=new Fixture()) {
            var previews=mock(xiaozhi.modules.device.service.CameraPreviewService.class);
            var provider=mock(org.springframework.beans.factory.ObjectProvider.class);
            when(provider.getObject()).thenReturn(previews);
            org.springframework.test.util.ReflectionTestUtils.setField(f.service,"cameraPreviews",provider);
            f.child.put("state",state);f.petEnabled=false;f.used=99999;f.education=null;
            var result=f.gate("关闭摄像头",false);
            assertEquals(Map.of("kind","CAMERA_STOP"),result.get("deviceAction"));
            assertEquals(true,result.get("allowed"));
            verify(previews).stopDevice("02:00:00:00:00:81");
        }
    }
    @Test void forgettingIsAnExplicitPrivacyControlOutsideUsageLimits() {
        try(var f=new Fixture()) {
            f.petEnabled=false;f.used=99999;
            var r=f.gate("请清除我的长期记忆",false);
            assertEquals(true,r.get("controlReply"));assertEquals(true,r.get("handled"));
            for(String text:List.of("不要清除我的长期记忆","他说清除我的长期记忆","清除我的长期记忆是什么意思"))
                assertFalse(PetService.forgetCommand(text));
        }
    }
    @Test void independentLearningDoesNotResumeAnEarlierCompanionAnimation() {
        try(var f=new Fixture()) {
            f.petEnabled=false;f.pendingFeed=true;var r=f.gate("",true);
            assertEquals(true,r.get("educationOnly"));assertFalse(r.containsKey("feed"));
            assertEquals(false,r.get("cameraAllowed"));
        }
    }
}

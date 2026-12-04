package xiaozhi.modules.monitor;

import java.time.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class ChildAgeStagesTest {
    @Test void usesAgeAtTheRecordDateIncludingBirthdayBoundaries() {
        assertEquals("3-5",ChildAgeStages.keyAt("2014-11-02","2020-11-01"));
        assertEquals("6-9",ChildAgeStages.keyAt("2014-11-02","2020-11-02"));
        assertEquals("10-13",ChildAgeStages.keyAt("2014-11-02","2024-11-02"));
        assertEquals("14-17",ChildAgeStages.keyAt("2014-11-02","2028-11-02"));
        assertEquals("18-20",ChildAgeStages.keyAt("2014-11-02","2032-11-02"));
    }
    @Test void neverGuessesFromMissingOrUnsupportedDates() {
        assertEquals(ChildAgeStages.UNKNOWN,ChildAgeStages.keyAt(null,"2026-11-02"));
        assertEquals(ChildAgeStages.UNKNOWN,ChildAgeStages.keyAt("2030-01-01","2026-11-02"));
        assertEquals(ChildAgeStages.UNKNOWN,ChildAgeStages.keyAt("2000-01-01","2026-11-02"));
    }
    @Test void selectingHistoryDoesNotAlterCurrentBirthDateOrPolicy() {
        var c=new HashMap<String,Object>(Map.of("birth_date",LocalDate.now(ChildAgeStages.ZONE).minusYears(12),"policy_version",7));
        var before=new HashMap<>(c);
        assertEquals("3-5",ChildAgeStages.resolve(c,"3-5"));
        assertEquals("10-13",ChildAgeStages.resolve(c,"current"));
        assertEquals(before,c);
        assertThrows(RuntimeException.class,()->ChildAgeStages.resolve(c,"3-5' OR 1=1"));
        assertThrows(RuntimeException.class,()->ChildAgeStages.requireCurrent(Map.of("age_stage","3-5"),"10-13"));
    }
    @Test void existingConsentCanBeReusedButAnExpandedScopeRequiresExplicitConfirmation() {
        var child=new HashMap<String,Object>(Map.of("state","ACTIVE","cloud_consent",1,"share_evidence",0,"retention_days",30,"safety_contact_id",7));
        var scope=Map.<String,Object>of("cloud",true,"childNotice",true);
        var request=new HashMap<String,Object>(Map.of("enabled",true,"shareEvidence",false,"retentionDays",30,"safetyContactId",7));
        assertFalse(MonitorService.requiresConsentConfirmation(child,scope,request,12));
        request.put("shareEvidence",true);assertTrue(MonitorService.requiresConsentConfirmation(child,scope,request,12));
        request.put("shareEvidence",false);request.put("retentionDays",90);assertTrue(MonitorService.requiresConsentConfirmation(child,scope,request,12));
        request.put("retentionDays",30);assertTrue(MonitorService.requiresConsentConfirmation(child,scope,request,5));
        child.put("state","PAUSED");assertTrue(MonitorService.requiresConsentConfirmation(child,scope,request,12));
    }
}

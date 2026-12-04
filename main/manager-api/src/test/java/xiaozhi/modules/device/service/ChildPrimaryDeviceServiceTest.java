package xiaozhi.modules.device.service;

import java.util.*;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import xiaozhi.common.exception.RenException;
import xiaozhi.common.redis.RedisUtils;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class ChildPrimaryDeviceServiceTest {
    static final String OLD="02:00:00:00:01:01", NEW="02:00:00:00:01:02";
    final JdbcTemplate db=mock(JdbcTemplate.class);
    final RedisUtils cache=mock(RedisUtils.class);
    final ChildPrimaryDeviceService service=new ChildPrimaryDeviceService(db,cache);
    @BeforeEach void owner() {
        when(db.queryForList(startsWith("SELECT id FROM ai_agent"),eq("agent"),eq(7L)))
            .thenReturn(List.of(Map.of("id","agent")));
    }
    void child(String current,long generation) {
        when(db.queryForList(startsWith("SELECT id,agent_id FROM ai_monitor_child"),eq("agent")))
            .thenReturn(List.of(Map.of("id","child","agent_id","agent")));
        var row=new HashMap<String,Object>();row.put("child_id","child");row.put("agent_id","agent");row.put("device_mac",current);row.put("generation",generation);
        when(db.queryForList(startsWith("SELECT * FROM ai_child_primary_device"),eq("child")))
            .thenReturn(List.of(row));
    }
    void device(String primary) {
        var row=new HashMap<String,Object>();row.put("child_id","child");row.put("agent_id","agent");row.put("primary_mac",primary);
        when(db.queryForList(startsWith("SELECT d.agent_id,c.id AS child_id"),anyString()))
            .thenReturn(List.of(row));
    }
    @Test void generalTestAgentRetainsMultipleDeviceSupport() {
        assertNull(service.prepare(7L,"agent",NEW,"client","pub",false,null,null,"123456"));
        verify(db,never()).update(anyString(),any(Object[].class));
    }
    @Test void aSecondOrdinaryChildBindingIsRejectedWithoutDeletingAnything() {
        child(OLD,3);
        assertThrows(RenException.class,()->service.prepare(7L,"agent",NEW,"client","pub",false,null,null,"123456"));
        verify(db,never()).update(anyString(),any(Object[].class));
    }
    @Test void existingHardwareCanRecoverWithoutReplacingThePet() {
        child(OLD,3);assertNull(service.prepare(7L,"agent",OLD,"client","pub",false,null,null,"123456"));
        verify(db,never()).update(anyString(),any(Object[].class));
    }
    @Test void preparingReplacementDoesNotDisableTheOldDevice() {
        child(OLD,3);
        assertNotNull(service.prepare(7L,"agent",NEW,"client","pub",true,OLD,3L,"123456"));
        verify(db).update(startsWith("INSERT INTO ai_child_device_transfer"),anyString(),eq("child"),eq("agent"),eq(OLD),eq(NEW),eq(3L),eq("client"),eq("pub"),eq(7L),any());
        verify(db,never()).update(startsWith("UPDATE ai_child_primary_device"),any(Object[].class));
        verify(db,never()).update(startsWith("DELETE"),any(Object[].class));
    }
    @Test void expiredRequestDoesNotBlockAFreshCodeOnTheSameHardware() {
        child(OLD,3);
        String expired=service.prepare(7L,"agent",NEW,"client","pub",true,OLD,3L,"111111");
        when(db.queryForList(startsWith("SELECT * FROM ai_child_device_transfer WHERE id="),eq(expired)))
            .thenReturn(List.of(Map.of("id",expired,"state","EXPIRED")));
        String fresh=service.prepare(7L,"agent",NEW,"client","pub",true,OLD,3L,"222222");
        assertNotEquals(expired,fresh);
        verify(db,never()).update(startsWith("DELETE"),any(Object[].class));
        verify(db,never()).update(startsWith("UPDATE ai_child_primary_device"),any(Object[].class));
    }
    @Test void retriesOfTheSamePhysicalCodeReuseThePendingRequest() {
        child(OLD,3);
        String first=service.prepare(7L,"agent",NEW,"client","pub",true,OLD,3L,"111111");
        when(db.queryForList(startsWith("SELECT * FROM ai_child_device_transfer WHERE child_id"),eq("child")))
            .thenReturn(List.of(Map.of("id",first)));
        assertEquals(first,service.prepare(7L,"agent",NEW,"client","pub",true,OLD,3L,"111111"));
        verify(db,times(1)).update(startsWith("INSERT INTO ai_child_device_transfer"),anyString(),eq("child"),eq("agent"),eq(OLD),eq(NEW),eq(3L),eq("client"),eq("pub"),eq(7L),any());
    }
    @Test void firstBindingAlsoWaitsForProofBeforeBecomingPrimary() {
        child(null,1);assertNotNull(service.prepare(7L,"agent",NEW,"client","pub",false,null,null,"123456"));
        verify(db,never()).update(startsWith("UPDATE ai_child_primary_device"),any(Object[].class));
    }
    @Test void staleParentTabCannotReplaceAnotherParentsNewPrimary() {
        child(OLD,4);
        assertThrows(RenException.class,()->service.prepare(7L,"agent",NEW,"client","pub",true,OLD,3L,"123456"));
        assertThrows(RenException.class,()->service.prepare(7L,"agent",NEW,"client","pub",true,NEW,4L,"123456"));
        verify(db,never()).update(anyString(),any(Object[].class));
    }
    @Test void missingReplacementSnapshotIsAValidationErrorRatherThanNullUnboxing() {
        child(OLD,3);
        assertThrows(RenException.class,()->service.prepare(7L,"agent",NEW,"client","pub",true,OLD,null,"123456"));
        verify(db,never()).update(anyString(),any(Object[].class));
    }
    @Test void sameMacIsRecoveryRatherThanAReplacement() {
        child(OLD,3);
        assertThrows(RenException.class,()->service.prepare(7L,"agent",OLD,"client","pub",true,OLD,3L,"123456"));
    }
    @Test void onlyOnePendingReplacementIsAccepted() {
        child(OLD,3);
        when(db.queryForList(startsWith("SELECT * FROM ai_child_device_transfer WHERE child_id"),eq("child")))
            .thenReturn(List.of(Map.of("id","other-request")));
        assertThrows(RenException.class,()->service.prepare(7L,"agent",NEW,"client","pub",true,OLD,3L,"123456"));
        verify(db,never()).update(startsWith("INSERT"),any(Object[].class));
    }
    Map<String,Object> pending(String revision,long generation) {
        return Map.of("id","request","credential_revision",revision,"expected_generation",generation,"old_mac",OLD);
    }
    void confirmation(Map<String,Object> request) {
        child(OLD,3);device(OLD);
        when(db.queryForList(startsWith("SELECT * FROM ai_child_device_transfer WHERE child_id"),eq("child"),eq(NEW),eq("client"),eq("pub")))
            .thenReturn(List.of(request));
    }
    @Test void successfulProofAtomicallySwitchesPrimaryAndKeepsAllHistory() {
        confirmation(pending("revision",3));assertEquals(OLD,service.confirm(NEW,"client","pub","revision"));
        verify(db).update(startsWith("UPDATE ai_child_primary_device SET device_mac=?"),eq(NEW),eq("child"));
        verify(db).update(startsWith("UPDATE ai_child_device_transfer SET state='COMPLETED'"),eq("request"));
        verify(db,never()).update(startsWith("DELETE"),any(Object[].class));
    }
    @Test void wrongCredentialCannotCommitReplacement() {
        confirmation(pending("revision",3));assertThrows(RenException.class,()->service.confirm(NEW,"client","pub","other"));
        verify(db,never()).update(anyString(),any(Object[].class));
    }
    @Test void concurrentChangeInvalidatesPendingProof() {
        confirmation(pending("revision",2));assertThrows(RenException.class,()->service.confirm(NEW,"client","pub","revision"));
        verify(db,never()).update(anyString(),any(Object[].class));
    }
    @Test void expiredOrCancelledTransferDoesNotDisableOldDevice() {
        child(OLD,3);device(OLD);
        assertThrows(RenException.class,()->service.confirm(NEW,"client","pub","revision"));
        assertTrue(service.isActive(OLD));assertFalse(service.isActive(NEW));
        verify(db,never()).update(anyString(),any(Object[].class));
    }
    @Test void pendingNewDeviceCanProveOtaButCannotAccessVoiceOrChildData() {
        device(OLD);
        when(db.queryForList(startsWith("SELECT id FROM ai_child_device_transfer WHERE new_mac"),eq(NEW),eq("client")))
            .thenReturn(List.of(Map.of("id","request")));
        assertTrue(service.mayAuthenticate(NEW,"client","ota"));
        assertFalse(service.mayAuthenticate(NEW,"client","ws"));
        assertFalse(service.mayAuthenticate(NEW,"client","companion"));
        assertThrows(RenException.class,()->service.requireActive(NEW));
    }
    @Test void retiredKeyCannotKeepAnAuthenticatedVoiceLease() {
        device(NEW);assertFalse(service.isActive(OLD));assertTrue(service.isActive(NEW));
        assertFalse(service.mayAuthenticate(OLD,"client","ws"));
    }
    @Test void legacyOrManualChildBindingCannotBypassPrimaryRule() {
        child(OLD,3);assertThrows(RenException.class,()->service.guardLegacyBind(7L,"agent"));
    }
    @Test void existingMultiDeviceTestDataIsNotSilentlyPrunedWhenAssigningAChild() {
        when(db.queryForList(startsWith("SELECT mac_address FROM ai_device"),eq("agent")))
            .thenReturn(List.of(Map.of("mac_address",OLD),Map.of("mac_address",NEW)));
        assertThrows(RenException.class,()->service.attachChild(7L,"child","agent"));
        verify(db,never()).update(anyString(),any(Object[].class));
    }
    @Test void cancellationInvalidatesThePendingGeneration() {
        child(OLD,3);
        when(db.update(startsWith("UPDATE ai_child_device_transfer SET state='CANCELLED' WHERE id"),eq("request"),eq("child"))).thenReturn(1);
        service.cancel(7L,"agent","request",3L);
        verify(db).update(startsWith("UPDATE ai_child_primary_device SET generation=generation+1"),eq("child"));
        verify(db,never()).update(startsWith("DELETE"),any(Object[].class));
    }
    @Test void completedReplacementIsIdempotentEvenIfParentRetriesOldSnapshot() {
        child(NEW,4);
        when(db.queryForList(startsWith("SELECT * FROM ai_child_device_transfer WHERE id="),anyString()))
            .thenReturn(List.of(Map.of("id","completed","state","COMPLETED")));
        assertNotNull(service.prepare(7L,"agent",NEW,"client","pub",true,OLD,3L,"123456"));
        verify(db,never()).update(anyString(),any(Object[].class));
    }
    @Test void unbindingKeepsHardwareMetadataAndChildIdentity() {
        child(OLD,3);assertTrue(service.release(7L,"agent",OLD));
        verify(db).update(startsWith("UPDATE ai_child_primary_device SET device_mac=NULL"),eq("child"));
        verify(db,never()).update(startsWith("DELETE"),any(Object[].class));
    }
    @Test void anotherAccountCannotInspectOrChangePrimary() {
        assertThrows(RenException.class,()->service.context(8L,"agent"));
        assertThrows(RenException.class,()->service.prepare(8L,"agent",NEW,"client","pub",true,OLD,3L,"123456"));
        verify(db,never()).update(anyString(),any(Object[].class));
    }
}

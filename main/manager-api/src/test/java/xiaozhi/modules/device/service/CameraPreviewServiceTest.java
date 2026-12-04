package xiaozhi.modules.device.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicLong;
import org.junit.jupiter.api.*;
import org.mockito.MockedStatic;
import org.springframework.jdbc.core.JdbcTemplate;
import xiaozhi.modules.device.entity.DeviceEntity;
import xiaozhi.modules.security.user.SecurityUser;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

class CameraPreviewServiceTest {
    final String mac="30:ed:a0:2b:76:d0";
    JdbcTemplate db;DeviceService devices;CameraPreviewService camera;MockedStatic<SecurityUser> security;
    AtomicLong tick=new AtomicLong(1_000_000_000L),wall=new AtomicLong(1800000000000L);
    @BeforeEach void setup(){
        db=mock(JdbcTemplate.class);devices=mock(DeviceService.class);camera=new CameraPreviewService(db,devices,new ObjectMapper());
        org.springframework.test.util.ReflectionTestUtils.setField(camera,"ticks",(java.util.function.LongSupplier)tick::get);
        org.springframework.test.util.ReflectionTestUtils.setField(camera,"wall",(java.util.function.LongSupplier)wall::get);
        security=mockStatic(SecurityUser.class);security.when(SecurityUser::getUserId).thenReturn(1L);
        when(db.queryForList(startsWith("SELECT c.id"),eq(mac),eq(1L))).thenReturn(List.of(Map.of("child_id","child","state","ACTIVE","camera_allowed",1,"enabled",1,"revision",2)));
        var device=new DeviceEntity();device.setId("device-row");when(devices.getDeviceByMacAddress(mac)).thenReturn(device);
    }
    @AfterEach void close(){security.close();}
    String start(){return ((Map<?,?>)camera.start(mac)).get("id").toString();}
    @Test void rawFrameIsReturnedOnlyToItsOwnerWithoutPersistingIt(){
        String id=start();when(devices.callDeviceTool(eq("device-row"),eq("self.camera.preview_frame"),anyMap()))
            .thenReturn(Map.of("jpeg",Base64.getEncoder().encodeToString(new byte[]{(byte)255,(byte)216,0,0,(byte)255,(byte)217})));
        assertTrue(((Map<?,?>)camera.frame(mac,id)).get("image").toString().startsWith("data:image/jpeg;base64,"));
        verify(devices).callDeviceTool("device-row","self.camera.preview_frame",Map.of("request_id",id));
        security.when(SecurityUser::getUserId).thenReturn(2L);assertThrows(RuntimeException.class,()->camera.frame(mac,id));
        verify(db,never()).update(anyString(),any(Object[].class));
    }
    @Test void RevocationDuringCaptureDiscardsTheFrame(){
        String id=start();when(devices.callDeviceTool(anyString(),anyString(),anyMap())).thenAnswer(call->{
            when(db.queryForList(startsWith("SELECT c.id"),eq(mac),eq(1L))).thenReturn(List.of(Map.of("child_id","child","state","ACTIVE","camera_allowed",0,"enabled",1,"revision",3)));
            return Map.of("jpeg","/9gAAP/Z");
        });assertThrows(RuntimeException.class,()->camera.frame(mac,id));
    }
    @Test void revokeThenReenableDoesNotResurrectTheOldLeaseOrInflightImage(){
        String id=start();when(devices.callDeviceTool(anyString(),anyString(),anyMap())).thenAnswer(call->{
            when(db.queryForList(startsWith("SELECT c.id"),eq(mac),eq(1L))).thenReturn(List.of(Map.of("child_id","child","state","ACTIVE","camera_allowed",1,"enabled",1,"revision",4)));
            return Map.of("jpeg","/9gAAP/Z","request_id",id);
        });
        assertThrows(RuntimeException.class,()->camera.frame(mac,id));
        tick.addAndGet(1_000_000_001L);assertThrows(RuntimeException.class,()->camera.frame(mac,id));
        assertNotEquals(id,start());
    }
    @Test void standbyCannotWakeAnOldPermissionVersion(){
        start();when(db.queryForList(startsWith("SELECT d.user_id"),eq(mac))).thenReturn(List.of(Map.of("user_id",1L,"child_id","child","state","ACTIVE","camera_allowed",1,"enabled",1,"revision",4)));
        assertFalse(camera.waiting(mac));
    }
    @Test void stoppedOrReplacedLeaseCannotReleaseFrames(){
        String id=start();camera.stop(mac,id);assertThrows(RuntimeException.class,()->camera.frame(mac,id));
        String old=start();start();assertThrows(RuntimeException.class,()->camera.frame(mac,old));verifyNoInteractions(devices);
    }
    @Test void localStopRevokesEveryBrowserLeaseAndCannotBePolledBackOn(){
        String id=start();camera.stopDevice(mac);
        assertThrows(RuntimeException.class,()->camera.frame(mac,id));assertFalse(camera.waiting(mac));
        verifyNoInteractions(devices);
        assertNotEquals(id,start());
    }
    @Test void asynchronousFrameWaitsWithoutTreatingItAsMalformedJpeg(){
        String id=start();when(devices.callDeviceTool(anyString(),anyString(),anyMap())).thenReturn(Map.of("waiting",true,"request_id",id));
        assertEquals(Map.of("waiting",true),camera.frame(mac,id));
        tick.addAndGet(1_000_000_001L);
        when(devices.callDeviceTool(anyString(),anyString(),anyMap())).thenReturn(Map.of("jpeg","/9gAAP/Z","request_id",id));
        assertTrue(((Map<?,?>)camera.frame(mac,id)).containsKey("image"));
    }
    @Test void physicalStopAndWrongRequestNeverReturnAFrame(){
        String id=start();when(devices.callDeviceTool(anyString(),anyString(),anyMap())).thenReturn(Map.of("stopped",true,"request_id",id));
        assertThrows(RuntimeException.class,()->camera.frame(mac,id));assertFalse(camera.waiting(mac));
        tick.addAndGet(1_000_000_001L);String next=start();
        when(devices.callDeviceTool(anyString(),anyString(),anyMap())).thenReturn(Map.of("jpeg","/9gAAP/Z","request_id",id));
        assertThrows(RuntimeException.class,()->camera.frame(mac,next));
    }
    @Test void malformedAndOversizedFramesAreRejected(){
        String id=start();when(devices.callDeviceTool(anyString(),anyString(),anyMap())).thenReturn(Map.of("jpeg","x".repeat(131073)));
        assertThrows(RuntimeException.class,()->camera.frame(mac,id));
    }
    @Test void disconnectedDeviceMayConnectThroughSignedStandbyPolling(){
        String id=start();when(db.queryForList(startsWith("SELECT d.user_id"),eq(mac))).thenReturn(List.of(Map.of("user_id",1L,"child_id","child","state","ACTIVE","camera_allowed",1,"enabled",1,"revision",2)));
        assertTrue(camera.waiting(mac));assertEquals(true,((Map<?,?>)camera.frame(mac,id)).get("waiting"));
        camera.stop(mac,id);assertFalse(camera.waiting(mac));
    }
    @Test void reopeningPreviewCannotCreateConcurrentCapturesOnTheSameDevice()throws Exception{
        var entered=new CountDownLatch(1);var release=new CountDownLatch(1);var pool=Executors.newSingleThreadExecutor();
        String first=start();
        when(devices.callDeviceTool(anyString(),anyString(),anyMap())).thenAnswer(call->{entered.countDown();assertTrue(release.await(3,TimeUnit.SECONDS));return Map.of("jpeg","/9gAAP/Z");});
        try{
            var old=pool.submit(()->{try(var owner=mockStatic(SecurityUser.class)){owner.when(SecurityUser::getUserId).thenReturn(1L);return assertThrows(RuntimeException.class,()->camera.frame(mac,first));}});
            assertTrue(entered.await(2,TimeUnit.SECONDS));camera.stop(mac,first);String next=start();
            assertThrows(RuntimeException.class,()->camera.frame(mac,next));verify(devices,times(1)).callDeviceTool(anyString(),anyString(),anyMap());
            release.countDown();old.get(3,TimeUnit.SECONDS);tick.addAndGet(1_000_000_001L);
            assertNotNull(((Map<?,?>)camera.frame(mac,next)).get("image"));
        }finally{release.countDown();pool.shutdownNow();}
    }
    @Test void reopeningCannotBypassFrameRateAndClockRollbackCannotExtendLeases(){
        when(devices.callDeviceTool(anyString(),anyString(),anyMap())).thenReturn(Map.of("jpeg","/9gAAP/Z"));
        String id=start();camera.frame(mac,id);camera.stop(mac,id);String next=start();
        assertThrows(RuntimeException.class,()->camera.frame(mac,next));
        wall.addAndGet(-86_400_000L);tick.addAndGet(120_000_000_000L);
        assertThrows(RuntimeException.class,()->camera.frame(mac,next));camera.prune();
        assertTrue(((Map<?,?>)org.springframework.test.util.ReflectionTestUtils.getField(camera,"leases")).isEmpty());
        assertTrue(((Map<?,?>)org.springframework.test.util.ReflectionTestUtils.getField(camera,"captures")).isEmpty());
    }
    @Test void disconnectedOrRevokedCaptureNeverReturnsAStaleWaitingResponse(){
        String id=start();when(devices.callDeviceTool(anyString(),anyString(),anyMap())).thenAnswer(call->{camera.stop(mac,id);return null;});
        assertThrows(RuntimeException.class,()->camera.frame(mac,id));
        tick.addAndGet(1_000_000_001L);String second=start();
        when(db.queryForList(startsWith("SELECT d.user_id"),eq(mac))).thenReturn(List.of(Map.of("user_id",1L,"child_id","child","state","ACTIVE","camera_allowed",0,"enabled",1,"revision",3)));
        assertFalse(camera.waiting(mac));assertThrows(RuntimeException.class,()->camera.frame(mac,second));
    }
    @Test void multipleDevicesCaptureInParallelAndAbandonedStateStaysBounded()throws Exception{
        when(db.queryForList(startsWith("SELECT c.id"),anyString(),eq(1L))).thenReturn(List.of(Map.of("child_id","child","state","ACTIVE","camera_allowed",1,"enabled",1,"revision",2)));
        when(devices.getDeviceByMacAddress(anyString())).thenAnswer(call->{var d=new DeviceEntity();d.setId(call.getArgument(0));return d;});
        var barrier=new CyclicBarrier(8);var pool=Executors.newFixedThreadPool(8);
        when(devices.callDeviceTool(anyString(),anyString(),anyMap())).thenAnswer(call->{barrier.await(3,TimeUnit.SECONDS);return Map.of("jpeg","/9gAAP/Z");});
        try{
            var jobs=new ArrayList<Future<Object>>();
            for(int i=0;i<8;i++){String address=String.format("02:00:00:00:00:%02x",i);String id=((Map<?,?>)camera.start(address)).get("id").toString();jobs.add(pool.submit(()->{try(var owner=mockStatic(SecurityUser.class)){owner.when(SecurityUser::getUserId).thenReturn(1L);return camera.frame(address,id);}}));}
            for(var job:jobs)assertNotNull(((Map<?,?>)job.get(4,TimeUnit.SECONDS)).get("image"));
        }finally{pool.shutdownNow();}
        tick.addAndGet(121_000_000_000L);camera.prune();
        for(int day=0;day<35;day++){
            for(int i=0;i<64;i++)camera.start(String.format("02:00:00:00:01:%02x",i));
            assertThrows(RuntimeException.class,()->camera.start("02:00:00:00:02:ff"));
            tick.addAndGet(86_400_000_000_000L);wall.addAndGet(86_400_000L);camera.prune();
            assertTrue(((Map<?,?>)org.springframework.test.util.ReflectionTestUtils.getField(camera,"captures")).isEmpty());
        }
    }
}

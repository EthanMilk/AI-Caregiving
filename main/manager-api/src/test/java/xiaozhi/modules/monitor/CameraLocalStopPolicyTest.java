package xiaozhi.modules.monitor;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.test.util.ReflectionTestUtils;
import xiaozhi.modules.device.service.CameraPreviewService;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
class CameraLocalStopPolicyTest {
    @Test void localCameraStopRevokesBrowserAccessWithoutStartingObservation(){
        var db=mock(JdbcTemplate.class);var camera=mock(CameraPreviewService.class);
        var provider=mock(ObjectProvider.class);when(provider.getObject()).thenReturn(camera);
        var service=new MonitorService(db,new ObjectMapper());ReflectionTestUtils.setField(service,"cameraPreviews",provider);
        var child=Map.<String,Object>of("id","c".repeat(32),"policy_version",2,"state","PAUSED");
        when(db.queryForList(anyString(),anyString())).thenReturn(List.of(child));
        var response=(Map<?,?>)service.turn(Map.of("mac","02:00:00:00:00:81","sessionId","session","eventId","e".repeat(32),"content","关闭摄像头"));
        assertEquals(Map.of("kind","CAMERA_STOP"),response.get("deviceAction"));assertEquals(false,response.get("record"));
        verify(camera).stopDevice("02:00:00:00:00:81");verify(db,never()).update(anyString(),any(Object[].class));
    }
}

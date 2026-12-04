package xiaozhi.modules.device.controller;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import static org.junit.jupiter.api.Assertions.*;
class CameraPreviewControllerTest {
    @Test void publicPreviewRequiresExplicitEnablementAndRealConnectorTls(){
        var service=org.mockito.Mockito.mock(xiaozhi.modules.device.service.CameraPreviewService.class);
        var controller=new CameraPreviewController(service);
        var r=new MockHttpServletRequest();r.setRemoteAddr("203.0.113.5");r.setSecure(true);
        r.setAttribute("jakarta.servlet.request.cipher_suite","TLS_AES_128_GCM_SHA256");
        assertThrows(RuntimeException.class,()->controller.start("device",r));
        org.springframework.test.util.ReflectionTestUtils.setField(controller,"remotePreviewEnabled",true);
        assertDoesNotThrow(()->controller.start("device",r));
        org.mockito.Mockito.verify(service).start("device");
        r.setSecure(false);assertThrows(RuntimeException.class,()->controller.frame("device","id",r));
        r.setSecure(true);r.removeAttribute("jakarta.servlet.request.cipher_suite");
        r.addHeader("X-Forwarded-Proto","https");assertThrows(RuntimeException.class,()->controller.frame("device","id",r));
        org.mockito.Mockito.verifyNoMoreInteractions(service);
    }
    @Test void onlyLocalNumericPeersAreAccepted(){
        var r=new MockHttpServletRequest();r.setRemoteAddr("192.168.3.180");assertDoesNotThrow(()->CameraPreviewController.local(r));
        r.setRemoteAddr("fd00::1");assertDoesNotThrow(()->CameraPreviewController.local(r));
        r.setRemoteAddr("8.8.8.8");assertThrows(RuntimeException.class,()->CameraPreviewController.local(r));
        r.setRemoteAddr("attacker.example");assertThrows(RuntimeException.class,()->CameraPreviewController.local(r));
    }
    @Test void localReverseProxyCannotExposePreviewToPublicForwardedClients(){
        var r=new MockHttpServletRequest();r.setRemoteAddr("127.0.0.1");r.addHeader("X-Forwarded-For","203.0.113.5, 192.168.0.2");
        assertThrows(RuntimeException.class,()->CameraPreviewController.local(r));
    }
}

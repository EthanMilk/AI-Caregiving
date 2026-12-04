package xiaozhi.modules.device.controller;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.spec.ECGenParameterSpec;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;
import xiaozhi.common.xss.XssHttpServletRequestWrapper;
import xiaozhi.modules.device.service.*;
import xiaozhi.modules.device.entity.DeviceEntity;
import xiaozhi.modules.device.dto.*;
import xiaozhi.modules.sys.service.SysParamsService;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.mockito.ArgumentMatchers.*;

class DeviceEnrollmentControllerTest {
    private final DeviceService devices=mock(DeviceService.class);
    private final DeviceAuthService auth=mock(DeviceAuthService.class);
    private final DeviceEnrollmentService enroll=mock(DeviceEnrollmentService.class);
    private final ObjectMapper json=new ObjectMapper();
    private final String mac="02:00:00:00:00:31",client="fresh-device";
    private OTAController controller() {
        var c=new OTAController(devices,mock(SysParamsService.class),auth,json,
                mock(xiaozhi.modules.pet.PetService.class),mock(CameraPreviewService.class));
        ReflectionTestUtils.setField(c,"enrollment",enroll);return c;
    }
    private String pub() throws Exception {
        var gen=KeyPairGenerator.getInstance("EC");gen.initialize(new ECGenParameterSpec("secp256r1"));
        return DeviceEnrollmentService.encodePublic(gen.generateKeyPair().getPublic());
    }
    private byte[] report(String pub) throws Exception {
        return json.writeValueAsBytes(Map.of("application",Map.of("version","2.7.19"),"enrollment",Map.of("public_key",pub)));
    }
    @Test void unsignedBoundDeviceCanReceiveOnlyEncryptedEnvelopeNeverTransportSettings() throws Exception {
        String pub=pub();when(devices.getDeviceByMacAddress(mac)).thenReturn(new DeviceEntity());
        when(enroll.delivery(mac,client,pub)).thenReturn(Map.of("algorithm",DeviceEnrollmentService.ALGORITHM,"ciphertext","encrypted"));
        var response=controller().checkOTAVersion(report(pub),mac,client,null,null);
        var body=json.readTree(response.getBody());assertEquals(200,response.getStatusCode().value());
        assertTrue(body.has("enrollment"));assertFalse(body.has("websocket"));assertFalse(body.has("mqtt"));
        verify(devices,never()).checkDeviceActive(anyString(),anyString(),any());
    }
    @Test void unboundDeviceReceivesPhysicalCodeButNoVoiceConfiguration() throws Exception {
        var activation=new DeviceReportRespDTO.Activation();activation.setCode("123456");
        when(enroll.start(eq(mac),eq(client),any(),any(),eq(false))).thenReturn(activation);
        var response=controller().checkOTAVersion(report(pub()),mac,client,null,null);
        var body=json.readTree(response.getBody());assertEquals("123456",body.path("activation").path("code").asText());
        assertFalse(body.has("websocket"));verify(devices,never()).checkDeviceActive(anyString(),anyString(),any());
    }
    @Test void malformedCurvePointCannotDowngradeToLegacyEnrollment() throws Exception {
        var response=controller().checkOTAVersion(report("04"+"0".repeat(128)),mac,client,null,null);
        assertEquals(400,response.getStatusCode().value());verifyNoInteractions(enroll);
    }
    @Test void missingPublicKeyDoesNotWeakenBoundDeviceProofCheck() {
        when(devices.getDeviceByMacAddress(mac)).thenReturn(new DeviceEntity());
        var response=controller().checkOTAVersion("{\"application\":{\"version\":\"2.7.19\"}}".getBytes(StandardCharsets.UTF_8),mac,client,null,null);
        assertEquals(403,response.getStatusCode().value());verifyNoInteractions(enroll);
    }

    @Test void signedCompanionPreservesTheFirstNameAndDoesNotStageItOnBadProof() throws Exception {
        var setup = mock(S31FirstSetupService.class);
        var pets = mock(xiaozhi.modules.pet.PetService.class);
        when(pets.standby(anyMap())).thenReturn(Map.of());
        var controller = new OTAController(devices, mock(SysParamsService.class), auth, json, pets,
                mock(CameraPreviewService.class));
        ReflectionTestUtils.setField(controller, "firstSetup", setup);
        var request = new MockHttpServletRequest("POST", "/ota/companion");
        request.setServletPath("/ota/companion");
        request.setContentType("application/json");
        var payload = "{\"firstSetupName\":\"元仔  一号\",\"offlineCapable\":false}".getBytes(StandardCharsets.UTF_8);
        request.setContent(payload);
        byte[] forwarded = new XssHttpServletRequestWrapper(request).getInputStream().readAllBytes();
        assertArrayEquals(payload, forwarded);
        String revision = "d".repeat(64);
        when(auth.verifyRevision(mac, client, "companion", "challenge", "valid", DeviceAuthService.sha256(payload)))
                .thenReturn(revision);
        assertEquals(403, controller.standby(forwarded, mac, client, "challenge", "invalid").getStatusCode().value());
        verifyNoInteractions(setup);
        assertEquals(200, controller.standby(forwarded, mac, client, "challenge", "valid").getStatusCode().value());
        verify(setup).stage(mac, revision, "元仔  一号");
        verify(pets).standby(argThat(req -> !req.containsKey("firstSetupName") && mac.equals(req.get("mac"))));
    }

    @Test void gatewayPublishesWssOnlyForTheProvedDeviceOnTheGatewayHostname() throws Exception {
        String gateway = "s31.example.test";
        String localUrl = "ws://192.168.0.200:8000/xiaozhi/v1/";
        var controller = controller();
        ReflectionTestUtils.setField(controller, "deviceVoiceGateway", new DeviceVoiceGateway(gateway, mac));
        byte[] signedReport = report(pub());
        String otherMac = "1c:29:04:d1:32:3b";
        when(devices.getDeviceByMacAddress(anyString())).thenReturn(new DeviceEntity());
        when(enroll.start(eq(mac), eq(client), any(), any(), eq(true)))
                .thenReturn(new DeviceReportRespDTO.Activation());
        when(auth.verify(eq(mac), eq(client), eq("ota"), eq("challenge"), eq("valid"), anyString()))
                .thenReturn(true);
        when(auth.verify(eq(otherMac), eq(client), eq("ota"), eq("challenge"), eq("valid"), anyString()))
                .thenReturn(true);
        when(devices.checkDeviceActive(anyString(), anyString(), any())).thenAnswer(call -> {
            var response = new DeviceReportRespDTO();
            var websocket = new DeviceReportRespDTO.Websocket();
            websocket.setUrl(localUrl);
            websocket.setToken("test-token");
            response.setWebsocket(websocket);
            return response;
        });
        var request = new MockHttpServletRequest();
        RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(request));
        try {
            request.setServerName(gateway);
            var newVoice = json.readTree(controller.checkOTAVersion(signedReport, mac, client, "challenge", "valid")
                    .getBody()).path("websocket");
            assertEquals("wss://" + gateway + "/xiaozhi/v1/", newVoice.path("url").asText());
            assertEquals("test-token", newVoice.path("token").asText());
            assertEquals(localUrl, json.readTree(controller.checkOTAVersion(signedReport, otherMac, client,
                    "challenge", "valid").getBody()).path("websocket").path("url").asText());
            assertFalse(json.readTree(controller.checkOTAVersion(signedReport, mac, client, "challenge", "bad")
                    .getBody()).has("websocket"));
            request.setServerName("192.168.0.200");
            assertEquals(localUrl, json.readTree(controller.checkOTAVersion(signedReport, mac, client,
                    "challenge", "valid").getBody()).path("websocket").path("url").asText());
        } finally {
            RequestContextHolder.resetRequestAttributes();
        }
    }
}

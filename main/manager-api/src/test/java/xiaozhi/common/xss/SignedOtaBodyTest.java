package xiaozhi.common.xss;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.util.AntPathMatcher;
import xiaozhi.modules.device.controller.OTAController;
import xiaozhi.modules.device.dto.DeviceReportRespDTO;
import xiaozhi.modules.device.entity.DeviceEntity;
import xiaozhi.modules.device.service.DeviceAuthService;
import xiaozhi.modules.device.service.DeviceService;
import xiaozhi.modules.sys.service.SysParamsService;

import java.nio.charset.StandardCharsets;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;

class SignedOtaBodyTest {
    private static final String MAC = "02:00:00:00:00:42";
    private static final String CLIENT = "test-device";
    private static final String REPORT = """
        {"application":{"name":"<script>alert(1)</script>","version":"2.7.11","compile_time":"Nov  4 2026T11:10:00Z"}}
        """;

    @Test void missingCompanionProofIsAnExplicitForbiddenResponseWithoutAnyBusinessSideEffects() throws Exception {
        var auth=mock(DeviceAuthService.class);
        var pets=mock(xiaozhi.modules.pet.PetService.class);
        var camera=mock(xiaozhi.modules.device.service.CameraPreviewService.class);
        var controller=new OTAController(mock(DeviceService.class),mock(SysParamsService.class),auth,new ObjectMapper(),pets,camera);
        var mvc=org.springframework.test.web.servlet.setup.MockMvcBuilders.standaloneSetup(controller).build();
        for(String missing:new String[]{"Device-Id","Client-Id","Device-Challenge","Device-Proof"}){
            var request=org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post("/ota/companion").contentType("application/json").content("{}");
            for(String name:new String[]{"Device-Id","Client-Id","Device-Challenge","Device-Proof"})
                if(!missing.equals(name))request.header(name,"test-value");
            mvc.perform(request).andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.status().isForbidden());
        }
        mvc.perform(org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post("/ota/companion").contentType("application/json"))
            .andExpect(org.springframework.test.web.servlet.result.MockMvcResultMatchers.status().isForbidden());
        verifyNoInteractions(auth,pets,camera);
    }

    @Test void validatesTheSignedBytesBeforeSanitizingDeviceReport() throws Exception {
        byte[] body = REPORT.getBytes(StandardCharsets.UTF_8);
        var auth = mock(DeviceAuthService.class);
        var devices = mock(DeviceService.class);
        when(devices.getDeviceByMacAddress(MAC)).thenReturn(new DeviceEntity());
        when(auth.verify(MAC, CLIENT, "ota", "challenge", "proof", DeviceAuthService.sha256(body))).thenReturn(true);
        when(devices.checkDeviceActive(eq(MAC), eq(CLIENT), any())).thenAnswer(call -> {
            xiaozhi.modules.device.dto.DeviceReportReqDTO report = call.getArgument(2);
            assertEquals("", report.getApplication().getName());
            return DeviceReportRespDTO.createError("test response");
        });
        var controller = new OTAController(devices, mock(SysParamsService.class), auth, new ObjectMapper(),mock(xiaozhi.modules.pet.PetService.class),mock(xiaozhi.modules.device.service.CameraPreviewService.class));
        var filter = new XssFilter(new XssProperties(), new AntPathMatcher());
        var request = new MockHttpServletRequest("POST", "/xiaozhi/ota/");
        request.setContextPath("/xiaozhi");
        request.setServletPath("/ota/");
        request.setContentType("application/json");
        request.setContent(body);
        filter.doFilter(request, new MockHttpServletResponse(), (received, response) -> {
            byte[] actual = received.getInputStream().readAllBytes();
            assertArrayEquals(body, actual);
            assertEquals(200, controller.checkOTAVersion(actual, MAC, CLIENT, "challenge", "proof").getStatusCode().value());
        });

        String filtered = XssUtils.filter(REPORT);
        assertTrue(filtered.contains("Nov 4 2026"));
        assertEquals(403, controller.checkOTAVersion(filtered.getBytes(StandardCharsets.UTF_8),
            MAC, CLIENT, "challenge", "proof").getStatusCode().value());
        verify(devices, times(1)).checkDeviceActive(eq(MAC), eq(CLIENT), any());
    }
}

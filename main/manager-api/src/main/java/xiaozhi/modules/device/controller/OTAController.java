package xiaozhi.modules.device.controller;

import java.nio.charset.StandardCharsets;
import java.util.Optional;

import org.apache.commons.lang3.StringUtils;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.ObjectMapper;

import io.swagger.v3.oas.annotations.Hidden;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.Parameter;
import io.swagger.v3.oas.annotations.enums.ParameterIn;
import io.swagger.v3.oas.annotations.tags.Tag;
import lombok.RequiredArgsConstructor;
import lombok.SneakyThrows;
import lombok.extern.slf4j.Slf4j;
import xiaozhi.common.constant.Constant;
import xiaozhi.common.utils.HttpContextUtils;
import xiaozhi.common.xss.XssUtils;
import xiaozhi.modules.device.dto.DeviceReportReqDTO;
import xiaozhi.modules.device.dto.DeviceReportRespDTO;
import xiaozhi.modules.device.entity.DeviceEntity;
import xiaozhi.modules.device.service.DeviceService;
import xiaozhi.modules.device.service.DeviceAuthService;
import xiaozhi.modules.device.service.DeviceVoiceGateway;
import xiaozhi.modules.device.service.S31FirstSetupService;
import xiaozhi.modules.device.service.S31InitializationService;
import xiaozhi.modules.device.service.S31WakeIdentityService;
import xiaozhi.modules.sys.service.SysParamsService;

@Tag(name = "设备管理", description = "OTA 相关接口")
@Slf4j
@RestController
@RequiredArgsConstructor
@RequestMapping("/ota/")
public class OTAController {
    @org.springframework.beans.factory.annotation.Autowired
    private xiaozhi.modules.device.service.ChildPrimaryDeviceService primaryDevices;
    @org.springframework.beans.factory.annotation.Autowired
    private xiaozhi.modules.device.service.DeviceEnrollmentService enrollment;
    @org.springframework.beans.factory.annotation.Autowired
    private DeviceVoiceGateway deviceVoiceGateway;
    @org.springframework.beans.factory.annotation.Autowired
    private S31FirstSetupService firstSetup;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private S31InitializationService initialization;
    @org.springframework.beans.factory.annotation.Autowired
    private S31WakeIdentityService wakeIdentity;
    @org.springframework.beans.factory.annotation.Autowired
    private xiaozhi.modules.monitor.MonitorDevicePlans companionPlans;
    private final DeviceService deviceService;
    private final SysParamsService sysParamsService;
    private final DeviceAuthService deviceAuth;
    private final ObjectMapper objectMapper;
    private final xiaozhi.modules.pet.PetService pets;
    private final xiaozhi.modules.device.service.CameraPreviewService camera;

    @PostMapping("companion")
    public ResponseEntity<?> standby(@RequestBody(required=false) byte[] body,
            @RequestHeader(value="Device-Id",required=false) String device,
            @RequestHeader(value="Client-Id",required=false) String client,
            @RequestHeader(value="Device-Challenge",required=false) String challenge,
            @RequestHeader(value="Device-Proof",required=false) String proof){
        if(body==null || body.length>2048 || StringUtils.isBlank(device) || StringUtils.isBlank(client)
                || StringUtils.isBlank(challenge) || StringUtils.isBlank(proof))
            return ResponseEntity.status(403).body(java.util.Map.of("error","DEVICE_PROOF_REQUIRED"));
        String revision = deviceAuth.verifyRevision(device, client, "companion", challenge, proof,
                DeviceAuthService.sha256(body));
        if (revision == null) return ResponseEntity.status(403).body(java.util.Map.of("error","DEVICE_PROOF_REQUIRED"));
        try{
            var input=objectMapper.readValue(body,new com.fasterxml.jackson.core.type.TypeReference<java.util.Map<String,Object>>(){});
            String mac = device.toLowerCase(java.util.Locale.ROOT);
            input.put("mac",mac);
            boolean planCapable=Integer.valueOf(1).equals(input.remove("planProtocol"));
            boolean fetchPlan=Boolean.TRUE.equals(input.remove("planFetch"));
            Object receivedPlan=input.remove("receivedPlan"),receivedVersion=input.remove("receivedPlanVersion");
            if(planCapable && fetchPlan){
                String payload=companionPlans.payload(mac);
                String signature=deviceAuth.companionPlanProof(mac,revision,challenge,payload);
                if(signature==null)return ResponseEntity.status(503).build();
                return ResponseEntity.ok().cacheControl(org.springframework.http.CacheControl.noStore())
                    .body(java.util.Map.of("program",payload,"proof",signature));
            }
            Object wakeVersion = input.remove("wakeProfileVersion");
            Object wakeApplied = input.remove("wakeProfileApplied");
            Object wakeRejected = input.remove("wakeProfileRejected");
            if (firstSetup != null && input.remove("firstSetupName") instanceof String name) {
                try {
                    firstSetup.stage(device, revision, name);
                } catch (RuntimeException unavailable) {
                    // A setup storage failure must not stop standby updates.
                    log.warn("S31 first setup could not be synchronized");
                }
            }
            // Keep the standby fields on their existing sanitized contract.
            if (input.get("ackState") instanceof String state) input.put("ackState", XssUtils.filter(state));
            var output=new java.util.LinkedHashMap<String,Object>((java.util.Map<String,Object>)pets.standby(input));
            output.put("controlWake",camera.waiting(device));
            if (planCapable && companionPlans.needsSync(mac,receivedPlan,receivedVersion)) output.put("syncPlan",true);
            if (Integer.valueOf(1).equals(wakeVersion)) {
                try {
                    var setup = initialization == null ? Optional.<java.util.Map<String, String>>empty()
                            : initialization.companionWakeProfile(mac, revision, challenge, wakeApplied, wakeRejected);
                    var profile = setup.orElseGet(() -> wakeIdentity.companionProfile(mac, revision, challenge, wakeApplied, wakeRejected));
                    if (!profile.isEmpty()) output.put("wakeProfile", profile);
                } catch (RuntimeException unavailable) {
                    log.warn("S31 wake profile temporarily unavailable");
                }
            }
            return ResponseEntity.ok().cacheControl(org.springframework.http.CacheControl.noStore()).body(output);
        }catch(Exception error){return ResponseEntity.badRequest().body(java.util.Map.of("error","COMPANION_UNAVAILABLE"));}
    }

    @GetMapping("challenge")
    public ResponseEntity<?> challenge(@RequestHeader("Device-Id") String deviceId,
            @RequestHeader("Client-Id") String clientId,
            @org.springframework.web.bind.annotation.RequestParam(defaultValue="ota") String purpose) {
        try { return ResponseEntity.ok(java.util.Map.of("challenge",deviceAuth.challenge(deviceId,clientId,purpose))); }
        catch (Exception e) { return ResponseEntity.badRequest().body(java.util.Map.of("error","DEVICE_AUTH_UNAVAILABLE")); }
    }

    @Operation(summary = "OTA版本和设备激活状态检查")
    @PostMapping
    public ResponseEntity<String> checkOTAVersion(
            @RequestBody byte[] requestBody,
            @Parameter(name = "Device-Id", description = "设备唯一标识", required = true, in = ParameterIn.HEADER) @RequestHeader("Device-Id") String deviceId,
            @Parameter(name = "Client-Id", description = "客户端标识", required = false, in = ParameterIn.HEADER) @RequestHeader(value = "Client-Id", required = false) String clientId,
            @RequestHeader(value="Device-Challenge",required=false) String challenge,
            @RequestHeader(value="Device-Proof",required=false) String proof) {
        if (StringUtils.isBlank(deviceId)) {
            return createResponse(DeviceReportRespDTO.createError("Device ID is required"));
        }
        if (StringUtils.isBlank(clientId)) {
            clientId = deviceId;
        }
        boolean macAddressValid = isMacAddressValid(deviceId);
        // 设备Id和Mac地址应是一致的, 并且必须需要application字段
        if (!macAddressValid) {
            return createResponse(DeviceReportRespDTO.createError("Invalid device ID"));
        }
        // Existing devices require physical provisioning. Public MAC/UUID values
        // must never be sufficient to obtain another device's transport token.
        DeviceReportReqDTO report;
        try { report=objectMapper.readValue(XssUtils.filter(new String(requestBody,StandardCharsets.UTF_8)),DeviceReportReqDTO.class); }
        catch(Exception e) { return ResponseEntity.badRequest().body("{\"error\":\"INVALID_DEVICE_REPORT\"}"); }
        if (report.getApplication()==null) return ResponseEntity.badRequest().body("{\"error\":\"INVALID_DEVICE_REPORT\"}");
        boolean bound=deviceService.getDeviceByMacAddress(deviceId)!=null;
        boolean proved=bound && deviceAuth.verify(deviceId,clientId,"ota",challenge,proof,DeviceAuthService.sha256(requestBody));
        String publicKey=xiaozhi.modules.device.service.DeviceEnrollmentService.publicKey(report);
        if(report.getEnrollment()!=null && publicKey==null)
            return ResponseEntity.badRequest().body("{\"error\":\"INVALID_ENROLLMENT\"}");
        if (!proved && publicKey!=null && enrollment!=null) {
            var response=new DeviceReportRespDTO();
            var envelope=bound ? enrollment.delivery(deviceId,clientId,publicKey) : null;
            if(envelope!=null) response.setEnrollment(envelope);
            else response.setActivation(enrollment.start(deviceId,clientId,report,
                sysParamsService.getValue(xiaozhi.common.constant.Constant.SERVER_FRONTED_URL,true),bound));
            // Neither a MAC nor the publicly fetchable encrypted envelope grants voice access.
            return createResponse(response);
        }
        if (bound && !proved)
            return ResponseEntity.status(403).contentType(MediaType.APPLICATION_JSON)
                .body("{\"error\":\"DEVICE_PROOF_REQUIRED\"}");
        if(proved && enrollment!=null) enrollment.confirm(deviceId,clientId,publicKey);
        if(proved && primaryDevices!=null && !primaryDevices.isActive(deviceId))
            return ResponseEntity.status(403).contentType(MediaType.APPLICATION_JSON).body("{\"error\":\"DEVICE_NOT_PRIMARY\"}");
        var response=deviceService.checkDeviceActive(deviceId,clientId,report);
        if (!bound) { response.setWebsocket(null);response.setMqtt(null); }
        if (proved && deviceVoiceGateway != null) {
            var request = HttpContextUtils.getHttpServletRequest();
            if (request != null) {
                deviceVoiceGateway.useFor(deviceId, request.getServerName(), response);
            }
        }
        return createResponse(response);
    }

    @Operation(summary = "设备快速检查激活状态")
    @PostMapping("activate")
    public ResponseEntity<String> activateDevice(
            @Parameter(name = "Device-Id", description = "设备唯一标识", required = true, in = ParameterIn.HEADER) @RequestHeader("Device-Id") String deviceId,
            @Parameter(name = "Client-Id", description = "客户端标识", required = false, in = ParameterIn.HEADER) @RequestHeader(value = "Client-Id", required = false) String clientId,
            @RequestHeader(value="Enrollment-Key",required=false) String publicKey) {
        if (StringUtils.isBlank(deviceId)) {
            return ResponseEntity.status(202).build();
        }
        DeviceEntity device = deviceService.getDeviceByMacAddress(deviceId);
        if (device == null) {
            return ResponseEntity.status(202).build();
        }
        if(publicKey!=null && (enrollment==null || enrollment.delivery(deviceId,clientId,publicKey)==null))
            return ResponseEntity.status(202).build();
        return ResponseEntity.ok("success");
    }

    @GetMapping
    @Hidden
    public ResponseEntity<String> getOTA() {
        String mqttUdpConfig = sysParamsService.getValue(Constant.SERVER_MQTT_GATEWAY, false);
        if (StringUtils.isBlank(mqttUdpConfig)) {
            return ResponseEntity.ok("OTA接口不正常，缺少mqtt_gateway地址，请登录智控台，在参数管理找到【server.mqtt_gateway】配置");
        }
        String wsUrl = sysParamsService.getValue(Constant.SERVER_WEBSOCKET, true);
        if (StringUtils.isBlank(wsUrl) || wsUrl.equals("null")) {
            return ResponseEntity.ok("OTA接口不正常，缺少websocket地址，请登录智控台，在参数管理找到【server.websocket】配置");
        }
        String otaUrl = sysParamsService.getValue(Constant.SERVER_OTA, true);
        if (StringUtils.isBlank(otaUrl) || otaUrl.equals("null")) {
            return ResponseEntity.ok("OTA接口不正常，缺少ota地址，请登录智控台，在参数管理找到【server.ota】配置");
        }
        return ResponseEntity.ok("OTA接口运行正常，websocket集群数量：" + wsUrl.split(";").length);
    }

    @SneakyThrows
    private ResponseEntity<String> createResponse(DeviceReportRespDTO deviceReportRespDTO) {
        ObjectMapper objectMapper = new ObjectMapper();
        objectMapper.setSerializationInclusion(JsonInclude.Include.NON_NULL);
        String json = objectMapper.writeValueAsString(deviceReportRespDTO);
        byte[] jsonBytes = json.getBytes(StandardCharsets.UTF_8);
        return ResponseEntity
                .ok()
                .contentType(MediaType.APPLICATION_JSON)
                .contentLength(jsonBytes.length)
                .body(json);
    }

    /**
     * 简单判断mac地址是否有效（非严格）
     * 
     * @param macAddress
     * @return
     */
    private boolean isMacAddressValid(String macAddress) {
        if (StringUtils.isBlank(macAddress)) {
            return false;
        }
        // MAC地址通常为12位十六进制数字，可以包含冒号或连字符分隔符
        String macPattern = "^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$";
        return macAddress.matches(macPattern);
    }
}
